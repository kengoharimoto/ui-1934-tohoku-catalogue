#!/usr/bin/env python3
"""
correct_sanskrit.py — Fix common OCR mis-readings of Sanskrit terms.

All corrections are based on well-established Buddhist Sanskrit vocabulary
where the correct IAST form is unambiguous regardless of context:

  Arya     → Ārya    (honorific prefix, always long ā)
  Śri      → Śrī     (honorific, always long ī)
  nama     → nāma    (particle "called/named", always long ā)
  sutra    → sūtra   (discourse, always long ū)
  dharani  → dhāraṇī (dhāraṇī, always long ā and retroflex ṇ + ī)
  sadhana  → sādhana (sādhana, always long ā)
  mahayana → mahāyāna
  tantraraja → tantrarāja

Corrections are applied to both the `sanskrit` field and `raw_block`.
Only whole-word matches are replaced (regex word boundaries) to avoid
corrupting unrelated substrings.

Usage
─────
    python3 scripts/correct_sanskrit.py            # apply
    python3 scripts/correct_sanskrit.py --dry-run  # preview only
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

# ── correction rules ───────────────────────────────────────────────────────
# Each entry: (compiled_regex, replacement, human_label)
# Order matters: more specific compound forms before their components.

_rules_raw = [
    # ── Ārya (honorific prefix in canonical titles) ─────────────────────────
    # Case-sensitive: only correct "Arya" (capital A, no macron).
    # "arya" in lowercase mid-word is left alone.
    (r'\bArya\b',           'Ārya',         'Arya → Ārya'),

    # ── Śrī (honorific, always ī) ───────────────────────────────────────────
    (r'\bŚri\b',            'Śrī',          'Śri → Śrī'),

    # ── mahāyāna compounds (most specific first) ────────────────────────────
    (r'\bmahāyānasutra\b',  'mahāyānasūtra','mahāyānasutra → mahāyānasūtra'),
    (r'\bmahayanasūtra\b',  'mahāyānasūtra','mahayanasūtra → mahāyānasūtra'),
    (r'\bmahayanasutra\b',  'mahāyānasūtra','mahayanasutra → mahāyānasūtra'),
    (r'\bmahayana\b',       'mahāyāna',     'mahayana → mahāyāna'),
    (r'\bmahāyana\b',       'mahāyāna',     'mahāyana → mahāyāna'),   # half-corrected

    # ── tantrarāja compound ─────────────────────────────────────────────────
    (r'\btantraraja\b',     'tantrarāja',   'tantraraja → tantrarāja'),

    # ── sūtra ────────────────────────────────────────────────────────────────
    # OCR variants: sütra, sútra, sùtra, etc. → sūtra
    (r'\bs[üúùû]tra\b',     'sūtra',        'sütra/sútra → sūtra'),
    (r'\bsutra\b',          'sūtra',        'sutra → sūtra'),

    # ── nāma (particle "called/named") ──────────────────────────────────────
    # OCR confuses macron-a with ä, ã, ă, â, à, á; fix all then plain "nama"
    (r'\bn[äãăâàá]ma\b',   'nāma',         'näma/nãma/etc. → nāma'),
    (r'\bnama\b',           'nāma',         'nama → nāma'),

    # ── dhāraṇī (ritual formula/spell) ──────────────────────────────────────
    (r'\bdharani\b',        'dhāraṇī',      'dharani → dhāraṇī'),

    # ── sādhana (practice text) ─────────────────────────────────────────────
    (r'\bsadhana\b',        'sādhana',      'sadhana → sādhana'),
]

RULES = [(re.compile(pat, re.UNICODE), repl, label)
         for pat, repl, label in _rules_raw]


def correct(text: str) -> str:
    """Apply all correction rules to a string."""
    if not text:
        return text
    for regex, repl, _ in RULES:
        text = regex.sub(repl, text)
    return text


# ── main ───────────────────────────────────────────────────────────────────

def main():
    DB_TMP.unlink(missing_ok=True)
    shutil.copy2(DB_WORKSPACE, DB_TMP)

    conn = sqlite3.connect(DB_TMP)
    conn.row_factory = sqlite3.Row
    cur  = conn.cursor()

    cur.execute(
        "SELECT tohoku_no, sanskrit, raw_block FROM entries ORDER BY tohoku_no"
    )
    rows = cur.fetchall()

    # Tally per-rule hits
    rule_hits = {label: 0 for _, _, label in RULES}

    changed  = 0
    samples  = []
    updates  = []

    for row in rows:
        no       = row["tohoku_no"]
        old_skt  = row["sanskrit"]  or ""
        old_raw  = row["raw_block"] or ""

        new_skt = correct(old_skt)
        new_raw = correct(old_raw)

        diff = {}
        if new_skt != old_skt:
            diff["sanskrit"]   = (old_skt, new_skt)
        if new_raw != old_raw:
            diff["raw_block"]  = (old_raw, new_raw)

        if diff:
            changed += 1
            updates.append((new_skt, new_raw, no))
            if len(samples) < 30:
                samples.append((no, diff))

    # Count per-rule
    for _, old_skt, old_raw, new_skt, new_raw in [
        (row["tohoku_no"], row["sanskrit"] or "", row["raw_block"] or "",
         correct(row["sanskrit"] or ""), correct(row["raw_block"] or ""))
        for row in rows
    ]:
        for regex, _, label in RULES:
            if regex.search(old_skt) or regex.search(old_raw):
                rule_hits[label] += 1

    print(f"Entries with changes: {changed} / {len(rows)}")
    print()
    print("Corrections by rule:")
    for label, n in rule_hits.items():
        if n:
            print(f"  {n:5d}  {label}")

    print()
    print("Sample changes (first 30 entries affected):")
    for no, diff in samples:
        print(f"\n  [{no}]")
        for field, (old, new) in diff.items():
            # Only show sanskrit diffs in samples to keep output readable
            if field == "sanskrit":
                print(f"    OLD: {old[:80]!r}")
                print(f"    NEW: {new[:80]!r}")

    if DRY_RUN:
        print("\n(dry-run — nothing written)")
        conn.close()
        return

    cur.executemany(
        "UPDATE entries SET sanskrit=?, raw_block=? WHERE tohoku_no=?",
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
