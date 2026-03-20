#!/usr/bin/env python3
"""
Search the Tohoku Catalogue database.

Usage:
  python3 search.py <query>          # search Sanskrit title or cross-refs
  python3 search.py 176              # look up by Tohoku number
  python3 search.py "Vimalakīrti"    # search Sanskrit titles
  python3 search.py --section RGYUD  # list entries in a section

Options:
  --section TEXT   Filter by section (BKAH-HGYUR, MDO-SDE, RGYUD, ...)
  --limit N        Max results (default 20)
  --full           Show full raw OCR block for each match
"""

import sys, sqlite3, argparse
from pathlib import Path

CATALOG_DIR = Path(__file__).parent.parent
# Use /tmp copy for reading (avoids bindfs SQLite I/O issues on some systems)
DB_TMP   = Path("/tmp/tohoku_catalogue.db")
DB_PATH  = CATALOG_DIR / "tohoku_catalogue.db"

def get_db():
    """Return a path to a readable SQLite DB, copying from workspace if needed."""
    if DB_TMP.exists():
        return DB_TMP
    if DB_PATH.exists():
        import shutil
        shutil.copy2(DB_PATH, DB_TMP)
        return DB_TMP
    return None

def fmt_entry(row, full=False):
    no, sec, folio, sanskrit, translators, revisers, cross_refs, raw = row
    lines = [
        f"  Tohoku No. {no}",
        f"  Section:     {sec}",
        f"  Folio:       {folio}",
        f"  Sanskrit:    {sanskrit}",
        f"  Translators: {translators}",
    ]
    if revisers:
        lines.append(f"  Revisers:    {revisers}")
    if cross_refs:
        lines.append(f"  Cross-refs:  {cross_refs}")
    if full and raw:
        lines.append(f"  --- Raw OCR block ---")
        for l in raw.splitlines()[:30]:
            lines.append("  " + l)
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
        print(f"Database not found. Run parse_and_build_db.py first.")
        sys.exit(1)

    conn = sqlite3.connect(db)
    cur  = conn.cursor()

    conditions = []
    params     = []

    if args.query:
        # Is it a number? → exact Tohoku lookup
        if args.query.strip().isdigit():
            conditions.append("tohoku_no = ?")
            params.append(int(args.query.strip()))
        else:
            # Full-text search across Sanskrit and cross-refs
            q = f"%{args.query.strip()}%"
            conditions.append("(sanskrit LIKE ? OR cross_refs LIKE ? OR raw_block LIKE ?)")
            params.extend([q, q, q])

    if args.section:
        conditions.append("section LIKE ?")
        params.append(f"%{args.section}%")

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    sql   = f"""
        SELECT tohoku_no, section, folio, sanskrit, translators, revisers, cross_refs, raw_block
        FROM entries {where}
        ORDER BY tohoku_no
        LIMIT {args.limit}
    """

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
        print(fmt_entry(row, full=args.full))
        print(f"  {'─'*56}")

if __name__ == "__main__":
    main()
