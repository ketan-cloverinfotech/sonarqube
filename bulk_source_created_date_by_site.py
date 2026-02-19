#!/usr/bin/env python3
import argparse
import sys
from datetime import datetime, timezone, timedelta
from typing import Optional, Tuple, Dict, Any, List

import requests
from openpyxl import load_workbook
from dateutil import parser as dtparser

IST = timezone(timedelta(hours=5, minutes=30))

def parse_dt(value, assume_tz=IST) -> str:
    """
    Parse Excel cell date/time into ISO string with timezone offset.
    Examples accepted:
      - 2024-01-30 10:30
      - 30/01/2024 10:30
      - 2024-01-30T10:30:00+05:30
      - Excel datetime cell
    """
    if value is None or str(value).strip() == "":
        raise ValueError("Empty SourceCreatedDate")

    if isinstance(value, datetime):
        dt = value
    else:
        # dayfirst=True helps with Indian formats like 30/01/2024
        dt = dtparser.parse(str(value), dayfirst=True)

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=assume_tz)

    # Alfresco REST accepts ISO-8601 with offset
    return dt.isoformat(timespec="seconds")

def afts_escape(s: str) -> str:
    return s.replace('"', '\\"')

def req_json(r: requests.Response) -> Dict[str, Any]:
    r.raise_for_status()
    return r.json()

def get_site_doclib_node_id(sess: requests.Session, base: str, site: str) -> str:
    """
    Returns nodeId of /Sites/<site>/documentLibrary container.
    """
    url = f"{base}/api/-default-/public/alfresco/versions/1/sites/{site}/containers/documentLibrary"
    data = req_json(sess.get(url, timeout=60))
    entry = data.get("entry") or {}
    node_id = entry.get("id")
    if not node_id:
        raise RuntimeError(f"Could not get documentLibrary container for site '{site}'. Response: {data}")
    return node_id

def find_child_folder_by_name(sess: requests.Session, base: str, parent_id: str, folder_name: str) -> Optional[str]:
    """
    Find a child folder (by cm:name) under given parent node.
    Uses /children API (works even without Solr).
    """
    # where supports simple filters; safest is list and match by name
    url = f"{base}/api/-default-/public/alfresco/versions/1/nodes/{parent_id}/children"
    params = {
        "include": "properties",
        "where": "(isFolder=true)",
        "maxItems": 200
    }
    data = req_json(sess.get(url, params=params, timeout=60))
    entries = data.get("list", {}).get("entries", [])
    for e in entries:
        ent = e.get("entry", {})
        if ent.get("name") == folder_name and ent.get("isFolder") is True:
            return ent.get("id")
    return None

def resolve_relative_path_folder(sess: requests.Session, base: str, doclib_id: str, relative_path: str) -> str:
    """
    Convert RelativePath like '/A/B/C' into folder nodeId by walking.
    """
    p = (relative_path or "").strip()
    if p == "" or p == "/":
        return doclib_id

    # normalize: remove leading/trailing slashes
    parts = [x for x in p.strip("/").split("/") if x]
    cur = doclib_id
    for part in parts:
        nxt = find_child_folder_by_name(sess, base, cur, part)
        if not nxt:
            raise RuntimeError(f"Folder not found in RelativePath. Missing '{part}' under nodeId={cur}")
        cur = nxt
    return cur

def search_doc_in_parent(sess: requests.Session, base: str, parent_folder_id: str,
                         name: str, title: Optional[str]) -> Tuple[Optional[str], int]:
    """
    Search documents inside a specific folder (parent) using AFTS.
    """
    clauses = [f'PARENT:"workspace://SpacesStore/{parent_folder_id}"',
               f'=cm:name:"{afts_escape(name)}"']
    if title:
        clauses.append(f'=cm:title:"{afts_escape(title)}"')

    query = " AND ".join(clauses)
    url = f"{base}/api/-default-/public/search/versions/1/search"
    payload = {
        "query": {"language": "afts", "query": query},
        "paging": {"maxItems": 50, "skipCount": 0},
        "include": ["path"]
    }
    data = req_json(sess.post(url, json=payload, timeout=60))
    entries = data.get("list", {}).get("entries", [])
    if not entries:
        return None, 0
    return entries[0]["entry"]["id"], len(entries)

def get_aspects(sess: requests.Session, base: str, node_id: str) -> List[str]:
    url = f"{base}/api/-default-/public/alfresco/versions/1/nodes/{node_id}?include=aspectNames"
    data = req_json(sess.get(url, timeout=60))
    return data.get("entry", {}).get("aspectNames", [])

def update_source_created_date(sess: requests.Session, base: str, node_id: str, iso_dt: str, dry_run: bool):
    aspects = set(get_aspects(sess, base, node_id))
    aspects.add("icr:sourceMetadata")

    payload = {
        "aspectNames": sorted(aspects),
        "properties": {"icr:sourceCreatedDate": iso_dt}
    }

    if dry_run:
        return {"dryRun": True, "nodeId": node_id, "payload": payload}

    url = f"{base}/api/-default-/public/alfresco/versions/1/nodes/{node_id}"
    return req_json(sess.put(url, json=payload, timeout=60))

def main():
    ap = argparse.ArgumentParser(description="Bulk update icr:sourceCreatedDate from Excel using Site + (optional) RelativePath.")
    ap.add_argument("--excel", required=True, help="Input .xlsx file")
    ap.add_argument("--sheet", default=None, help="Sheet name (default: active sheet)")
    ap.add_argument("--base-url", default="http://127.0.0.1:8080/alfresco", help="Repo base URL")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="admin")
    ap.add_argument("--assume-ist", action="store_true", help="Assume IST for dates without timezone (recommended)")
    ap.add_argument("--dry-run", action="store_true", help="Do not update, only print what would be updated")
    args = ap.parse_args()

    tz = IST if args.assume_ist else timezone.utc
    base = args.base_url.rstrip("/")

    wb = load_workbook(args.excel)
    ws = wb[args.sheet] if args.sheet else wb.active

    # headers
    header_row = next(ws.iter_rows(min_row=1, max_row=1))
    headers = [str(c.value).strip() if c.value else "" for c in header_row]
    col = {h: i for i, h in enumerate(headers)}

    required = ["Name", "SourceCreatedDate", "Site"]
    for h in required:
        if h not in col:
            print(f"ERROR: Missing required column '{h}'. Found headers: {headers}", file=sys.stderr)
            sys.exit(2)

    # Optional columns
    has_title = "Title" in col
    has_relpath = "RelativePath" in col

    sess = requests.Session()
    sess.auth = (args.user, args.password)
    sess.headers.update({"Content-Type": "application/json"})

    # Cache doclib nodeId per site to avoid repeated calls
    site_doclib_cache: Dict[str, str] = {}

    ok = 0
    not_found = 0
    ambiguous = 0
    failed = 0

    for row_idx, row in enumerate(ws.iter_rows(min_row=2), start=2):
        name = row[col["Name"]].value
        site = row[col["Site"]].value
        dt_val = row[col["SourceCreatedDate"]].value
        title = row[col["Title"]].value if has_title else None
        relpath = row[col["RelativePath"]].value if has_relpath else None

        if not name or not site or not dt_val:
            print(f"[Row {row_idx}] SKIP: Name/Site/SourceCreatedDate missing")
            continue

        name = str(name).strip()
        site = str(site).strip()
        title = str(title).strip() if title is not None and str(title).strip() != "" else None
        relpath = str(relpath).strip() if relpath is not None and str(relpath).strip() != "" else None

        try:
            iso_dt = parse_dt(dt_val, assume_tz=tz)
        except Exception as e:
            print(f"[Row {row_idx}] ERROR date parse '{dt_val}': {e}")
            failed += 1
            continue

        try:
            doclib_id = site_doclib_cache.get(site)
            if not doclib_id:
                doclib_id = get_site_doclib_node_id(sess, base, site)
                site_doclib_cache[site] = doclib_id

            parent_folder_id = resolve_relative_path_folder(sess, base, doclib_id, relpath) if relpath else doclib_id

            node_id, count = search_doc_in_parent(sess, base, parent_folder_id, name, title)
            if not node_id:
                print(f"[Row {row_idx}] NOT FOUND: site='{site}' relPath='{relpath or '/'}' name='{name}' title='{title}'")
                not_found += 1
                continue

            if count > 1:
                print(f"[Row {row_idx}] AMBIGUOUS ({count} matches): site='{site}' relPath='{relpath or '/'}' name='{name}' title='{title}' (updating first match)")
                ambiguous += 1

            update_source_created_date(sess, base, node_id, iso_dt, args.dry_run)
            print(f"[Row {row_idx}] OK: site={site} path={relpath or '/'} name={name} -> {iso_dt} (nodeId={node_id})")
            ok += 1

        except requests.HTTPError as e:
            msg = e.response.text if e.response is not None else str(e)
            print(f"[Row {row_idx}] HTTP ERROR: {msg}")
            failed += 1
        except Exception as e:
            print(f"[Row {row_idx}] ERROR: {e}")
            failed += 1

    print(f"\nDONE. Updated={ok}, NotFound={not_found}, Ambiguous={ambiguous}, Failed={failed}, DryRun={args.dry_run}")

if __name__ == "__main__":
    main()
