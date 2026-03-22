#!/usr/bin/env python3
"""
clean_spaces.py — Remove OCR-introduced spurious spaces from the catalogue DB.

Three categories of fixes
─────────────────────────
1. Japanese / CJK field
   OCR word-detection splits every ideograph/kana into its own token, leaving
   spaces between all adjacent Japanese characters.  We collapse those spaces
   while preserving intentional spaces before ASCII content.

2. Tibetan script field
   Same OCR artefact: spaces are inserted between consecutive Tibetan-script
   characters (U+0F00–U+0FFF).  Remove them.

3. All fields
   • Strip leading / trailing whitespace
   • Collapse runs of 2+ spaces → one space
   • Remove trailing " ." noise (common OCR artefact at end of title blocks)

Usage
─────
    python3 scripts/clean_spaces.py            # apply to DB
    python3 scripts/clean_spaces.py --dry-run  # show changes, don't write
"""

import csv
import re
import shutil
import sqlite3
import sys
from pathlib import Path

# ── paths ──────────────────────────────────────────────────────────────────
DB_WORKSPACE = Path(__file__).parent.parent / "tohoku_catalogue.db"
DB_TMP       = Path("/tmp/tohoku_catalogue.db")
CSV_PATH     = Path(__file__).parent.parent / "tohoku_catalogue.csv"

DRY_RUN = "--dry-run" in sys.argv

# ── character-class regexes ────────────────────────────────────────────────
# Japanese: CJK unified ideographs, kana, CJK punctuation, fullwidth forms
JP_CHAR   = r"[\u3000-\u9fff\uff00-\uffef]"
# Also remove space before common Japanese punctuation marks
JP_PUNC   = r"[。、・：；！？「」『』【】（）…]"

# Tibetan Unicode block
TBET_CHAR = r"[\u0F00-\u0FFF]"


# ── per-field cleaning functions ───────────────────────────────────────────

def clean_japanese(v: str) -> str:
    """Remove OCR-inserted spaces between adjacent Japanese characters."""
    if not v:
        return v
    # Iteratively remove spaces between two adjacent Japanese chars
    prev = None
    while prev != v:
        prev = v
        v = re.sub(rf"({JP_CHAR})\s+({JP_CHAR})", r"\1\2", v)
    # Remove space before Japanese punctuation
    v = re.sub(rf"\s+({JP_PUNC})", r"\1", v)
    # General tidy-up
    v = _tidy(v)
    return v


def clean_tibetan(v: str) -> str:
    """Remove OCR-inserted spaces between adjacent Tibetan script characters,
    and also between CJK characters that appear inline in this field."""
    if not v:
        return v
    prev = None
    while prev != v:
        prev = v
        v = re.sub(rf"({TBET_CHAR})\s+({TBET_CHAR})", r"\1\2", v)
    # Also clean any CJK text embedded in the field
    prev = None
    while prev != v:
        prev = v
        v = re.sub(rf"({JP_CHAR})\s+({JP_CHAR})", r"\1\2", v)
    v = re.sub(rf"\s+({JP_PUNC})", r"\1", v)
    v = _tidy(v)
    return v


def clean_generic(v: str) -> str:
    """Light clean for Sanskrit, Wylie, cross-refs, translators, revisers."""
    if not v:
        return v
    # Remove trailing ' .' or '. ' noise
    v = re.sub(r"\s+\.\s*$", "", v)
    v = _tidy(v)
    return v


def _tidy(v: str) -> str:
    """Collapse multiple spaces; strip."""
    v = re.sub(r"  +", " ", v)
    return v.strip()


# ── field → cleaning function map ─────────────────────────────────────────
CLEANERS = {
    "tibetan":     clean_tibetan,
    "tibetan_wyl": clean_generic,
    "japanese":    clean_japanese,
    "sanskrit":    clean_generic,
    "cross_refs":  clean_japanese,
    "translators": clean_japanese,
    "revisers":    clean_japanese,
    "raw_block":   clean_tibetan,   # handles both Tibetan-script and CJK spaces
}


# ── main ───────────────────────────────────────────────────────────────────

def main():
    # Work on /tmp copy so bindfs SQLite locking is not an issue
    DB_TMP.unlink(missing_ok=True)
    shutil.copy2(DB_WORKSPACE, DB_TMP)

    conn = sqlite3.connect(DB_TMP)
    conn.row_factory = sqlite3.Row
    cur  = conn.cursor()

    cur.execute(
        "SELECT tohoku_no, tibetan, tibetan_wyl, japanese, sanskrit, "
        "cross_refs, translators, revisers, raw_block FROM entries ORDER BY tohoku_no"
    )
    rows = cur.fetchall()

    changed = 0
    samples = []

    updates = []
    for row in rows:
        no   = row["tohoku_no"]
        diff = {}
        for field, fn in CLEANERS.items():
            old = row[field] or ""
            new = fn(old)
            if new != old:
                diff[field] = (old, new)

        if diff:
            changed += 1
            new_vals = {f: CLEANERS[f](row[f] or "") for f in CLEANERS}
            updates.append((
                new_vals["tibetan"],
                new_vals["tibetan_wyl"],
                new_vals["japanese"],
                new_vals["sanskrit"],
                new_vals["cross_refs"],
                new_vals["translators"],
                new_vals["revisers"],
                new_vals["raw_block"],
                no,
            ))
            if len(samples) < 20:
                samples.append((no, diff))

    print(f"Entries with changes: {changed} / {len(rows)}")
    print()
    print("Sample changes (first 20 entries affected):")
    for no, diff in samples:
        print(f"  [{no}]")
        for field, (old, new) in diff.items():
            print(f"    {field}:")
            print(f"      OLD: {old[:100]!r}")
            print(f"      NEW: {new[:100]!r}")

    if DRY_RUN:
        print("\n(dry-run — nothing written)")
        conn.close()
        return

    cur.executemany(
        """UPDATE entries SET
               tibetan=?, tibetan_wyl=?, japanese=?, sanskrit=?,
               cross_refs=?, translators=?, revisers=?, raw_block=?
           WHERE tohoku_no=?""",
        updates,
    )
    conn.commit()
    conn.close()

    # Copy back to workspace
    shutil.copy2(DB_TMP, DB_WORKSPACE)
    print(f"\nSQLite updated: {DB_WORKSPACE}")

    # Rebuild CSV
    conn2 = sqlite3.connect(DB_TMP)
    conn2.row_factory = sqlite3.Row
    cur2  = conn2.cursor()
    cur2.execute(
        "SELECT tohoku_no, section, folio, tibetan, tibetan_wyl, japanese, "
        "sanskrit, cross_refs, translators, revisers, raw_block FROM entries ORDER BY tohoku_no"
    )
    csv_rows = cur2.fetchall()
    conn2.close()

    fieldnames = ["tohoku_no", "section", "folio", "tibetan", "tibetan_wyl",
                  "japanese", "sanskrit", "cross_refs", "translators", "revisers",
                  "raw_block"]
    with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in csv_rows:
            writer.writerow(dict(r))

    print(f"CSV updated:    {CSV_PATH}")


if __name__ == "__main__":
    main()
