#!/usr/bin/env python3
import argparse
import subprocess
import sys
import os
import json
import sqlite3
from datetime import datetime

# -----------------------------------------------------------------------------
# UNIVERSAL DATASETTE BUILDER V7 (Polished)
# -----------------------------------------------------------------------------
# Fixes:
# 1. Fixed Python SyntaxWarning using raw strings (r"") for JS content.
# 2. Added clean exit on Ctrl+C (KeyboardInterrupt).
# 3. Improved curl command with User-Agent to avoid potential blocks.
# -----------------------------------------------------------------------------

def log(message, verbose=False):
    if verbose: print(f"[INFO] {message}")
    elif message.startswith(">>"): print(message)

def determine_unique_basename(base_name):
    if os.path.exists(f"{base_name}.csv") or os.path.exists(f"{base_name}.db"):
        return f"{base_name}_{datetime.now().strftime('%Y%m%d%H%M')}"
    return base_name

def check_and_install_plugins():
    required = ["datasette", "sqlite-utils"]
    plugin = "datasette-cluster-map"
    
    for tool in required:
        try: subprocess.run([tool, "--version"], capture_output=True, check=True)
        except: print(f"Error: Missing {tool}. Install via pipx."); sys.exit(1)

    print(">> Checking Map plugin...")
    try:
        installed = subprocess.run(["datasette", "plugins"], capture_output=True, text=True).stdout
        if plugin not in installed:
            print(f"   Installing {plugin}...")
            subprocess.run(["pipx", "inject", "datasette", plugin], check=True)
    except: pass

def download_csv(url, target, verbose):
    log(f">> Downloading {url}...", verbose)
    # Added User-Agent to prevent server-side blocking/throttling
    cmd = ["curl", "-L", "-f", "-A", "Mozilla/5.0", "-o", target, url]
    subprocess.run(cmd, check=True)

def process_derived_columns(db, table, args, verbose):
    if not args: return
    conn = sqlite3.connect(db)
    cur = conn.cursor()
    log(f">> Processing derived columns...", verbose)
    for rule in args:
        p = rule.split(":")
        if len(p) < 3: continue
        tgt, src, mode = p[0], p[1], p[2]
        try: cur.execute(f"ALTER TABLE {table} ADD COLUMN {tgt} TEXT")
        except: pass
        
        if mode == "substr" and len(p)>=5:
            cur.execute(f"UPDATE {table} SET {tgt} = substr({src}, {p[3]}, {p[4]})")
        elif mode == "concat":
            cols = src.split(",")
            sep = p[3] if len(p)>3 else ""
            logic = f" || '{sep}' || ".join(cols)
            cur.execute(f"UPDATE {table} SET {tgt} = {logic}")
        conn.commit()
    conn.close()

def detect_coordinates(db, table, verbose):
    conn = sqlite3.connect(db)
    cur = conn.cursor()
    cur.execute(f"PRAGMA table_info({table})")
    cols = {row[1].lower(): row[1] for row in cur.fetchall()}
    conn.close()
    
    lat = next((cols[c] for c in ["latitude", "lat", "geo_lat"] if c in cols), None)
    lon = next((cols[c] for c in ["longitude", "lon", "lng"] if c in cols), None)
    return lat, lon

def generate_assets(css_file, js_file, map_height):
    # CSS: Map Height + Left Sidebar Layout
    css_content = f"""
    .leaflet-container {{ height: {map_height} !important; width: 100%; margin-bottom: 20px; border: 1px solid #ccc; }}
    @media (min-width: 800px) {{
        .page-table {{ display: flex; flex-direction: row-reverse; justify-content: space-between; align-items: flex-start; }}
        .facet-results {{ width: 25%; margin-right: 20px; padding-right: 10px; border-right: 1px solid #ddd; }}
        .content {{ width: 73%; }}
    }}
    .js-facet-select {{ width: 100%; padding: 8px; margin-bottom: 10px; border: 1px solid #ccc; border-radius: 4px; background: #f9f9f9; }}
    """
    
    # JS: Converts List -> Dropdown + Alphabetical Sort
    # NOTE: Using r""" (raw string) to avoid SyntaxWarning with regex \d
    js_content = r"""
    document.addEventListener("DOMContentLoaded", function() {
        const facets = document.querySelectorAll('.facet-results .facet-info');
        
        facets.forEach(facet => {
            const list = facet.nextElementSibling;
            if (!list || list.tagName !== 'UL') return;
            
            const items = Array.from(list.querySelectorAll('li')).map(li => {
                const link = li.querySelector('a');
                if (!link) return null;
                const isSelected = li.classList.contains('selected');
                const url = link.getAttribute('href');
                let text = link.innerText.replace(/✖/, '').trim();
                // Regex for count extraction
                const countMatch = link.innerText.match(/\(([\d,]+)\)$/);
                const count = countMatch ? parseInt(countMatch[1].replace(/,/g, '')) : 0;
                const cleanName = text.replace(/\s\([\d,]+\)$/, '');
                
                return { url, text: cleanName, count, fullLabel: text, selected: isSelected };
            }).filter(i => i);

            // Sort Alphabetical A-Z
            items.sort((a, b) => a.text.localeCompare(b.text));

            const select = document.createElement('select');
            select.className = 'js-facet-select';
            
            const defaultOpt = document.createElement('option');
            defaultOpt.text = "Filtrer " + facet.innerText.trim() + "...";
            defaultOpt.value = "";
            select.add(defaultOpt);

            items.forEach(item => {
                const opt = document.createElement('option');
                opt.value = item.url;
                opt.text = item.fullLabel;
                if (item.selected) {
                    opt.selected = true;
                    defaultOpt.text = "(Effacer le filtre)";
                    defaultOpt.value = item.url;
                }
                select.add(opt);
            });

            select.addEventListener('change', (e) => {
                if(e.target.value) window.location.href = e.target.value;
            });

            list.style.display = 'none';
            facet.after(select);
        });
    });
    """
    
    with open(css_file, "w") as f: f.write(css_content)
    with open(js_file, "w") as f: f.write(js_content)

def run_build(args):
    check_and_install_plugins()

    base = determine_unique_basename(args.base_name)
    csv_f, db_f = f"{base}.csv", f"{base}.db"
    meta_f, css_f, js_f = f"{base}_meta.json", f"{base}_style.css", f"{base}_script.js"

    print(f"--- BUILDING V7: {base} ---")
    
    if not os.path.exists(csv_f): download_csv(args.csv_url, csv_f, args.verbose)
    
    log(">> Importing to SQLite...", args.verbose)
    cmd = ["sqlite-utils", "insert", db_f, args.table_name, csv_f, "--csv"]
    if args.delimiter: cmd += ["--delimiter", args.delimiter]
    if args.encoding: cmd += ["--encoding", args.encoding]
    subprocess.run(cmd, check=True)

    if args.derive_column: process_derived_columns(db_f, args.table_name, args.derive_column, args.verbose)

    if args.numeric:
        log(">> Converting numbers...", args.verbose)
        cmd = ["sqlite-utils", "transform", db_f, args.table_name]
        for c in args.numeric: cmd += ["--type", c, "float"]
        subprocess.run(cmd, check=True)

    lat, lon = args.lat, args.lon
    if not lat: lat, lon = detect_coordinates(db_f, args.table_name, args.verbose)
    if lat and lon:
        log(f">> Configuring Map ({lat}, {lon})...", args.verbose)
        try: subprocess.run(["sqlite-utils", "transform", db_f, args.table_name, "--type", lat, "float", "--type", lon, "float"], check=True, stdout=subprocess.DEVNULL)
        except: pass

    generate_assets(css_f, js_f, args.map_height)

    metadata = {
        "title": f"Explorer: {base}",
        "extra_css_urls": [f"/{css_f}"],
        "extra_js_urls": [f"/{js_f}"],
        "databases": {
            os.path.splitext(db_f)[0]: {
                "tables": {
                    args.table_name: {
                        "sort": "rowid",
                        "facets": args.facets if args.facets else []
                    }
                }
            }
        }
    }
    
    if lat and lon:
        metadata["databases"][os.path.splitext(db_f)[0]]["tables"][args.table_name]["plugins"] = {
            "datasette-cluster-map": {"latitude_column": lat, "longitude_column": lon}
        }

    with open(meta_f, "w") as f: json.dump(metadata, f, indent=4)

    print("\n" + "="*60)
    print(" SUCCES - LANCER LA COMMANDE SUIVANTE :")
    print("="*60)
    print(f"datasette {db_f} --metadata {meta_f} --static root:. --setting default_facet_size 200 --port 8001")
    print(f"\nURL: http://localhost:8001/{os.path.splitext(db_f)[0]}/{args.table_name}")

def main():
    parser = argparse.ArgumentParser(description="Universal Datasette Builder V7")
    parser.add_argument("--csv_url", required=True)
    parser.add_argument("--base_name", default="data")
    parser.add_argument("--table_name", default="items")
    parser.add_argument("--force_download", action="store_true")
    parser.add_argument("--delimiter", default=None)
    parser.add_argument("--encoding", default="utf-8")
    parser.add_argument("--facets", nargs="+")
    parser.add_argument("--derive_column", action="append")
    parser.add_argument("--numeric", nargs="+")
    parser.add_argument("--lat")
    parser.add_argument("--lon")
    parser.add_argument("--map_height", default="500px")
    parser.add_argument("--verbose", action="store_true")
    
    args = parser.parse_args()
    
    try:
        run_build(args)
    except KeyboardInterrupt:
        print("\n\n[!] Operation cancelled by user.")
        sys.exit(0)
    except subprocess.CalledProcessError as e:
        print(f"\n[!] Error during subprocess execution: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
