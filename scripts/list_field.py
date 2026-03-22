#!/usr/bin/env python3
"""
list_field.py — Print all non-empty entries for a given field.

Usage
─────
    python3 scripts/list_field.py <field>
    python3 scripts/list_field.py <field> --section <SECTION>
    python3 scripts/list_field.py <field> --sort no|field
    python3 scripts/list_field.py --fields          # list available field names

Examples
────────
    python3 scripts/list_field.py japanese
    python3 scripts/list_field.py sanskrit --sort field
    python3 scripts/list_field.py translators --section RGYUD
    python3 scripts/list_field.py tibetan_wyl > wylie_titles.txt
"""

import sqlite3
import sys
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "tohoku_catalogue.db"

FIELDS = ["tibetan", "tibetan_wyl", "japanese", "sanskrit",
          "cross_refs", "translators", "revisers", "raw_block"]

FIELD_LABELS = {
    "tibetan":     "① Tibetan script",
    "tibetan_wyl": "② Wylie transliteration",
    "japanese":    "③ Japanese/Chinese",
    "sanskrit":    "④ Sanskrit",
    "cross_refs":  "⑤ Cross-references",
    "translators": "⑦ Translators",
    "revisers":    "⑧ Revisers",
    "raw_block":   "   Raw OCR block",
}


def usage():
    print(__doc__)
    sys.exit(0)


def main():
    args = sys.argv[1:]

    if not args or "--help" in args or "-h" in args:
        usage()

    if "--fields" in args:
        print("Available fields:")
        for f in FIELDS:
            print(f"  {f:15s}  {FIELD_LABELS[f]}")
        sys.exit(0)

    field = args[0]
    if field not in FIELDS:
        print(f"Unknown field '{field}'. Available fields:")
        for f in FIELDS:
            print(f"  {f}")
        sys.exit(1)

    # Optional flags
    section = None
    sort_by = "no"   # default: sort by Tohoku number
    i = 1
    while i < len(args):
        if args[i] == "--section" and i + 1 < len(args):
            section = args[i + 1].upper()
            i += 2
        elif args[i] == "--sort" and i + 1 < len(args):
            sort_by = args[i + 1]
            i += 2
        else:
            i += 1

    if sort_by not in ("no", "field"):
        print(f"--sort must be 'no' or 'field', got '{sort_by}'")
        sys.exit(1)

    order = "tohoku_no" if sort_by == "no" else field

    conn = sqlite3.connect(DB_PATH)
    cur  = conn.cursor()

    query = f"SELECT tohoku_no, section, {field} FROM entries WHERE {field} != ''"
    params = []
    if section:
        query += " AND section = ?"
        params.append(section)
    query += f" ORDER BY {order}"

    cur.execute(query, params)
    rows = cur.fetchall()
    conn.close()

    label = FIELD_LABELS.get(field, field)
    header = f"{label}  ({len(rows)} entries"
    if section:
        header += f", section {section}"
    header += ")"
    print(header)
    print("─" * len(header))

    for no, sec, value in rows:
        print(f"{no:5d}  {value}")


if __name__ == "__main__":
    main()
