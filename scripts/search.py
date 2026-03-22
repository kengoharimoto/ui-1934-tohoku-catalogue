#!/usr/bin/env python3
"""
Search the Tohoku Catalogue database.

Usage:
  python3 search.py <query>              # search Sanskrit, Tibetan, Japanese, cross-refs
  python3 search.py 176                  # look up by Tohoku number
  python3 search.py "Vimalakīrti"        # search Sanskrit titles
  python3 search.py "維摩"               # search Japanese/Chinese titles
  python3 search.py "dri-ma-med"         # search Tibetan Wylie transliterations
  python3 search.py --section RGYUD      # list entries in a section

Options:
  --section TEXT   Filter by section (BKAH-HGYUR, MDO-SDE, RGYUD, ...)
  --limit N        Max results (default 20)
  --full           Show full raw OCR block for each match
"""

import sys, sqlite3, argparse, shutil
from pathlib import Path

CATALOG_DIR = Path(__file__).parent.parent
DB_TMP  = Path("/tmp/tohoku_catalogue.db")
DB_PATH = CATALOG_DIR / "tohoku_catalogue.db"

def get_db():
    """Return a path to a readable SQLite DB, copying from workspace if newer."""
    if DB_PATH.exists():
        # Always use workspace copy if it is newer than the cached /tmp copy
        if not DB_TMP.exists() or DB_PATH.stat().st_mtime > DB_TMP.stat().st_mtime:
            shutil.copy2(DB_PATH, DB_TMP)
        return DB_TMP
    if DB_TMP.exists():
        return DB_TMP
    return None

def has_column(conn, table, col):
    cur = conn.execute(f"PRAGMA table_info({table})")
    return any(row[1] == col for row in cur.fetchall())

def fmt_entry(row, cols, full=False):
    d = dict(zip(cols, row))
    lines = [
        f"  Tohoku No. {d['tohoku_no']}",
        f"  Section:    {d.get('section','')}",
        f"  Folio:      {d.get('folio','')}",
    ]
    if d.get('tibetan'):
        lines.append(f"  Tibetan ①:  {d['tibetan'][:120]}")
    if d.get('tibetan_wyl'):
        lines.append(f"  Wylie   ②:  {d['tibetan_wyl'][:100]}")
    if d.get('japanese'):
        lines.append(f"  Japanese③:  {d['japanese'][:100]}")
    if d.get('sanskrit'):
        lines.append(f"  Sanskrit④:  {d['sanskrit']}")
    if d.get('cross_refs'):
        lines.append(f"  Cross-ref⑤: {d['cross_refs']}")
    if d.get('translators'):
        lines.append(f"  Translator: {d['translators']}")
    if d.get('revisers'):
        lines.append(f"  Revisor:    {d['revisers']}")
    if full and d.get('raw_block'):
        lines.append("  --- Raw OCR block ---")
        for ln in d['raw_block'].splitlines()[:30]:
            lines.append("  " + ln)
    return "\n".join(lines)

def main():
    parser = argparse.ArgumentParser(description="Search the Tohoku Catalogue database")
    parser.add_argument("query", nargs="?", help="Search term or Tohoku number")
    parser.add_argument("--section", help="Filter by section")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--full", action="store_true", help="Show full OCR block")
    args = parser.parse_args()

    db = get_db()
    if not db:
        print("Database not found. Run parse_and_build_db.py first.")
        sys.exit(1)

    conn = sqlite3.connect(db)

    # Detect schema version
    has_tibetan     = has_column(conn, 'entries', 'tibetan')
    has_tibetan_wyl = has_column(conn, 'entries', 'tibetan_wyl')
    has_cross_refs  = has_column(conn, 'entries', 'cross_refs')

    if has_tibetan and has_tibetan_wyl:
        # Current full schema (marker-aware build)
        select = ("tohoku_no, section, folio, tibetan, tibetan_wyl, japanese, "
                  "sanskrit, cross_refs, translators, revisers, raw_block")
        cols   = ["tohoku_no", "section", "folio", "tibetan", "tibetan_wyl",
                  "japanese", "sanskrit", "cross_refs", "translators", "revisers", "raw_block"]
        search_fields = "(tibetan LIKE ? OR tibetan_wyl LIKE ? OR japanese LIKE ? OR sanskrit LIKE ? OR cross_refs LIKE ? OR raw_block LIKE ?)"
        search_count  = 6
    elif has_tibetan_wyl:
        # Previous Vision OCR schema (no tibetan column)
        select = ("tohoku_no, section, folio, tibetan_wyl, japanese, "
                  "sanskrit, translators, revisers, cross_refs, raw_block")
        cols   = ["tohoku_no", "section", "folio", "tibetan_wyl", "japanese",
                  "sanskrit", "translators", "revisers", "cross_refs", "raw_block"]
        search_fields = "(tibetan_wyl LIKE ? OR japanese LIKE ? OR sanskrit LIKE ? OR cross_refs LIKE ? OR raw_block LIKE ?)"
        search_count  = 5
    else:
        # Legacy Tesseract schema
        select = "tohoku_no, section, folio, sanskrit, translators, revisers, cross_refs, raw_block"
        cols   = ["tohoku_no", "section", "folio", "sanskrit", "translators",
                  "revisers", "cross_refs", "raw_block"]
        search_fields = "(sanskrit LIKE ? OR cross_refs LIKE ? OR raw_block LIKE ?)"
        search_count  = 3

    cur        = conn.cursor()
    conditions = []
    params     = []

    if args.query:
        if args.query.strip().isdigit():
            conditions.append("tohoku_no = ?")
            params.append(int(args.query.strip()))
        else:
            q = f"%{args.query.strip()}%"
            conditions.append(search_fields)
            params.extend([q] * search_count)

    if args.section:
        conditions.append("section LIKE ?")
        params.append(f"%{args.section}%")

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    sql   = f"SELECT {select} FROM entries {where} ORDER BY tohoku_no LIMIT {args.limit}"

    cur.execute(sql, params)
    rows = cur.fetchall()
    conn.close()

    if not rows:
        print("No results found.")
        return

    print(f"\n{'='*60}")
    print(f"  {len(rows)} result(s)  (limit={args.limit})")
    print(f"{'='*60}")
    for row in rows:
        print(fmt_entry(row, cols, full=args.full))
        print(f"  {'─'*56}")

if __name__ == "__main__":
    main()
