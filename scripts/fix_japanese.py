#!/usr/bin/env python3
"""
fix_japanese.py — Repair OCR artefacts in the Japanese field.

Four targeted fixes
───────────────────
1. Leading field-marker leak  ("3 " prefix)
   The ③ marker is sometimes OCR'd as plain ASCII "3" and left at the start
   of the Japanese field:  "3 聖 , 般若..."  →  "聖, 般若..."
   Pattern: strip a leading digit followed by space when the next char is CJK.

2. Trailing marker digits  (" 5", " 7", " 8" at end of field)
   The ⑤⑦⑧ markers bleed into the preceding field as a trailing digit:
   "通帙第一一二 5"  →  "通帙第一一二"
   Pattern: strip a trailing isolated digit (5, 7, 8) preceded by whitespace.

3. CJK-space-period  ("大 ." → "大.")
   Catalog abbreviations like "(大 . No." use a Western period after a CJK
   character with a spurious space inserted by OCR word-detection.

4. CJK-space-comma  ("聖 ," → "聖,")
   Same artefact for commas: "聖 , 般若..."  →  "聖, 般若..."

Usage
─────
    python3 scripts/fix_japanese.py            # apply
    python3 scripts/fix_japanese.py --dry-run  # preview only
"""

import csv
import re
import shutil
import sqlite3
import sys
from pathlib import Path

DB_WORKSPACE = Path(__file__).parent.parent / "tohoku_catalogue.db"
DB_TMP       = Path("/tmp/tohoku_catalogue.db")
CSV_PATH     = Path(__file__).parent.parent / "tohoku_catalogue.csv"

DRY_RUN = "--dry-run" in sys.argv

# ── character classes ───────────────────────────────────────────────────────
JP_CHAR = r"[\u3000-\u9fff\uff00-\uffef]"


def fix_japanese(v: str) -> str:
    """Apply all four targeted OCR fixes to a Japanese field value."""
    if not v:
        return v

    # 1. Strip leading "3 " (field-marker ③ leaked as ASCII digit)
    #    Only when the character immediately after the space is CJK.
    v = re.sub(rf"^3\s+(?={JP_CHAR})", "", v)

    # 2. Strip trailing marker digit (5, 7, or 8) preceded by whitespace
    v = re.sub(r"\s+[578]\s*$", "", v)

    # 3. Remove space between CJK char and a Western period
    v = re.sub(rf"({JP_CHAR})\s+\.", r"\1.", v)

    # 4. Remove space between CJK char and a comma
    v = re.sub(rf"({JP_CHAR})\s+,", r"\1,", v)

    # General tidy-up: collapse multiple spaces, strip ends
    v = re.sub(r"  +", " ", v)
    v = v.strip()

    return v


def main():
    DB_TMP.unlink(missing_ok=True)
    shutil.copy2(DB_WORKSPACE, DB_TMP)

    conn = sqlite3.connect(DB_TMP)
    conn.row_factory = sqlite3.Row
    cur  = conn.cursor()

    cur.execute("SELECT tohoku_no, japanese FROM entries ORDER BY tohoku_no")
    rows = cur.fetchall()

    changed = 0
    samples = []
    updates = []

    for row in rows:
        no  = row["tohoku_no"]
        old = row["japanese"] or ""
        new = fix_japanese(old)

        if new != old:
            changed += 1
            updates.append((new, no))
            if len(samples) < 40:
                samples.append((no, old, new))

    print(f"Entries with changes: {changed} / {len(rows)}")
    print()
    print("Sample changes (first 40 affected entries):")
    for no, old, new in samples:
        print(f"  [{no}]")
        print(f"    OLD: {old[:100]!r}")
        print(f"    NEW: {new[:100]!r}")

    if DRY_RUN:
        print("\n(dry-run — nothing written)")
        conn.close()
        return

    cur.executemany(
        "UPDATE entries SET japanese=? WHERE tohoku_no=?",
        updates,
    )
    conn.commit()
    conn.close()

    shutil.copy2(DB_TMP, DB_WORKSPACE)
    print(f"\nSQLite updated: {DB_WORKSPACE}")

    # Rebuild CSV
    conn2 = sqlite3.connect(DB_TMP)
    conn2.row_factory = sqlite3.Row
    cur2  = conn2.cursor()
    cur2.execute(
        "SELECT tohoku_no, section, folio, tibetan, tibetan_wyl, japanese, "
        "sanskrit, cross_refs, translators, revisers, raw_block "
        "FROM entries ORDER BY tohoku_no"
    )
    csv_rows = cur2.fetchall()
    conn2.close()

    fieldnames = ["tohoku_no", "section", "folio", "tibetan", "tibetan_wyl",
                  "japanese", "sanskrit", "cross_refs", "translators",
                  "revisers", "raw_block"]
    with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in csv_rows:
            writer.writerow(dict(r))

    print(f"CSV updated:    {CSV_PATH}")


if __name__ == "__main__":
    main()
