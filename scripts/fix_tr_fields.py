#!/usr/bin/env python3
"""
fix_tr_fields.py — Move misplaced Translator / Revisor content to the right fields.

Problems this fixes
───────────────────
1. cross_refs ends with "T. PersonName" or "T. * PersonName"
   → Strip it from cross_refs; write to translators if better.

2. cross_refs ends with "R. PersonName"
   → Strip it from cross_refs; write to revisers if better.

3. japanese field ends with ". T. PersonName" or ". R. PersonName"
   → Same treatment.

4. translators field contains "R. PersonName" (misassigned by parser)
   → Split at R.; keep left part in translators, right part → revisers.

5. "8 R." / "7 T." numeric marker prefixes leaked into field values
   → Strip the leading digit.

Safe-guards
───────────
• "T. 闕" (translator unknown) is kept in place (not extracted as a name).
• "7 T." alone (entry has no Tibetan translation) is left intact.
• Never overwrites a non-empty translators/revisers unless the new value is
  strictly longer.

Usage
─────
    python3 scripts/fix_tr_fields.py            # apply
    python3 scripts/fix_tr_fields.py --dry-run  # preview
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

# ── regex patterns ───────────────────────────────────────────────────────────

# Capital letter that starts a person name (includes IAST extended Latin)
CAP = r"[A-ZÁÉÍÓÚŚĀḌṬṆṂḤḶŚŁ]"

# T. marker followed by optional "* " and a person name
# Negative lookahead: don't match T. 闕 or T. No. or bare "7 T." / "T." at EOL
_T_NAME = rf"T\.\s+\*?\s*(?!闕|No\.?\s|$)({CAP}[^\n]*)"

# Match T. at start of field or after whitespace/period
T_IN_FIELD = re.compile(
    rf"(?:(?:^|(?<=[.\s]))\s*)({_T_NAME})", re.DOTALL
)
# Simple split: find leftmost T. marker position
T_SPLIT    = re.compile(rf"(.*?)\s*\bT\.\s+\*?\s*(?!闕|No\.?)({CAP}.*)", re.DOTALL)

# R. marker
R_SPLIT    = re.compile(rf"(.*?)\s*\bR\.\s+\*?\s*(?!闕|No\.?)({CAP}.*)", re.DOTALL)

# Numeric OCR-prefix on translator/revisor (e.g. "8 R. …" or "7 T. …")
DIGIT_PREFIX = re.compile(r"^\d\s+([TR]\.)")


def _clean(v: str) -> str:
    """Collapse multiple spaces, strip trailing punctuation/spaces."""
    v = re.sub(r"\s{2,}", " ", v)
    v = v.strip().rstrip(" .,")
    return v


def _trim_tr(v: str) -> str:
    """
    Remove trailing garbage from an extracted translator/revisor string.

    Valid name characters: Basic Latin + Latin Extended (U+0000–U+024F),
    spaces, commas, hyphens, parentheses, apostrophes.
    Any period followed by something outside that range is end-of-name noise
    (CJK, Tibetan, Thai, digits as folio refs, etc.).
    """
    # Strip at first ". NON-LATIN" pattern
    v = re.sub(
        r"\s*\.\s*(?=[^\u0000-\u024F\s,\-()\'\"]|[0-9]).*",
        "", v, flags=re.DOTALL,
    )
    # Also stop at " . (" which marks a sub-entry parenthetical
    v = re.sub(r"\s*\.\s+\(.*", "", v, flags=re.DOTALL)
    # Remove replacement characters / obvious OCR garbage at end
    v = re.sub(r"[\ufffd\uffff]+.*$", "", v)
    return _clean(v)


def _is_person_name(s: str) -> bool:
    """Heuristic: looks like 'Firstname , Second - name' not a number/Tibetan/etc."""
    if not s:
        return False
    if not re.match(rf"^{CAP}", s):
        return False
    # Reject pure Tibetan script blobs
    if re.search(r"[\u0F00-\u0FFF]", s):
        return False
    return True


def _better(old: str, new: str) -> bool:
    """Return True if new is a better (longer meaningful) value than old."""
    new = _clean(new)
    if not new or not _is_person_name(new):
        return False
    if not old:
        return True
    old = _clean(old)
    # Only upgrade when the candidate starts with the same name token
    # (i.e. it's a fuller version of the same person, not a different person).
    def _first_token(s):
        return re.split(r"[\s,.(]", s)[0].lower()
    if _first_token(old) != _first_token(new):
        return False
    return len(new) > len(old)


def split_tr_rv(text: str):
    """
    Split 'text' into (body, translator_part, revisor_part).
    body        = everything before the first T./R. marker
    translator  = content after T. marker (and before R. if any)
    revisor     = content after R. marker
    """
    tr = rv = ""

    # Try to find T. split
    m_t = T_SPLIT.match(text)
    if m_t:
        body   = m_t.group(1)
        tr_raw = m_t.group(2)
        # Within the T. block, look for a nested R.
        m_r2 = R_SPLIT.match(tr_raw)
        if m_r2:
            tr = _trim_tr(m_r2.group(1))
            rv = _trim_tr(m_r2.group(2))
        else:
            tr = _trim_tr(tr_raw)
        text = body

    # Also look for R. in remaining body (no T. was present)
    if not tr:
        m_r = R_SPLIT.match(text)
        if m_r:
            text = m_r.group(1)
            rv   = _trim_tr(m_r.group(2))

    return _clean(text), tr, rv


def fix_entry(row: sqlite3.Row):
    """
    Return a dict of changed fields, or empty dict if nothing changed.
    """
    no   = row["tohoku_no"]
    jp   = row["japanese"]   or ""
    xr   = row["cross_refs"] or ""
    tr   = row["translators"] or ""
    rv   = row["revisers"]   or ""

    new_jp = jp
    new_xr = xr
    new_tr = tr
    new_rv = rv

    # ── 1. Strip T./R. from cross_refs ──────────────────────────────────────
    xr_body, xr_tr, xr_rv = split_tr_rv(xr)
    if xr_tr or xr_rv:
        new_xr = xr_body
        if _better(new_tr, xr_tr):
            new_tr = _clean(xr_tr)
        if _better(new_rv, xr_rv):
            new_rv = _clean(xr_rv)

    # ── 2. Strip T./R. from japanese ────────────────────────────────────────
    # Only strip if T./R. appears after a period (i.e. is a field-end marker)
    jp_body, jp_tr, jp_rv = split_tr_rv(jp)
    if jp_tr and _is_person_name(jp_tr):
        new_jp = jp_body
        if _better(new_tr, jp_tr):
            new_tr = _clean(jp_tr)
        if _better(new_rv, jp_rv):
            new_rv = _clean(jp_rv)

    # ── 3. Move R. content out of translators ────────────────────────────────
    m = DIGIT_PREFIX.match(new_tr)
    if m:
        new_tr = new_tr[m.start(1):]          # strip leading "8 " / "7 "
    tr_body, _, tr_rv = split_tr_rv(new_tr)
    # split_tr_rv won't find T. in translators (it starts fresh), but will find R.
    m_r2 = R_SPLIT.match(new_tr)
    if m_r2:
        new_tr = _clean(m_r2.group(1))
        candidate_rv = _trim_tr(m_r2.group(2))
        if _better(new_rv, candidate_rv):
            new_rv = candidate_rv

    # Strip leading "8 R." / "8 T." numeric prefix from revisers too
    m2 = DIGIT_PREFIX.match(new_rv)
    if m2:
        new_rv = new_rv[m2.end():].strip()

    # ── collect changes ──────────────────────────────────────────────────────
    changes = {}
    if new_jp != jp:   changes["japanese"]   = new_jp
    if new_xr != xr:   changes["cross_refs"] = new_xr
    if new_tr != tr:   changes["translators"] = new_tr
    if new_rv != rv:   changes["revisers"]    = new_rv
    return changes


def main():
    DB_TMP.unlink(missing_ok=True)
    shutil.copy2(DB_WORKSPACE, DB_TMP)

    conn = sqlite3.connect(DB_TMP)
    conn.row_factory = sqlite3.Row
    cur  = conn.cursor()
    cur.execute(
        "SELECT tohoku_no, japanese, cross_refs, translators, revisers "
        "FROM entries ORDER BY tohoku_no"
    )
    rows = cur.fetchall()

    all_changes = {}   # tohoku_no → {field: new_value}
    samples     = []

    for row in rows:
        ch = fix_entry(row)
        if ch:
            all_changes[row["tohoku_no"]] = ch
            if len(samples) < 30:
                samples.append((row, ch))

    print(f"Entries with changes: {len(all_changes)} / {len(rows)}")
    print()
    for row, ch in samples:
        no = row["tohoku_no"]
        print(f"  [{no}]")
        for field, new_val in ch.items():
            old_val = row[field] or ""
            print(f"    {field}:")
            print(f"      OLD: {old_val[:100]!r}")
            print(f"      NEW: {new_val[:100]!r}")

    if DRY_RUN:
        print("\n(dry-run — nothing written)")
        conn.close()
        return

    # Apply updates
    for no, ch in all_changes.items():
        sets   = ", ".join(f"{f}=?" for f in ch)
        vals   = list(ch.values()) + [no]
        cur.execute(f"UPDATE entries SET {sets} WHERE tohoku_no=?", vals)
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

    fieldnames = [
        "tohoku_no", "section", "folio", "tibetan", "tibetan_wyl",
        "japanese", "sanskrit", "cross_refs", "translators", "revisers", "raw_block",
    ]
    with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in csv_rows:
            writer.writerow(dict(r))

    print(f"CSV updated:    {CSV_PATH}")

    # Summary stats
    conn3 = sqlite3.connect(DB_TMP)
    conn3.row_factory = sqlite3.Row
    cur3  = conn3.cursor()
    cur3.execute("SELECT COUNT(*) FROM entries WHERE translators != ''")
    with_tr = cur3.fetchone()[0]
    cur3.execute("SELECT COUNT(*) FROM entries WHERE revisers != ''")
    with_rv = cur3.fetchone()[0]
    cur3.execute("SELECT COUNT(*) FROM entries")
    total = cur3.fetchone()[0]
    conn3.close()
    print(f"\nTranslator coverage: {with_tr}/{total} ({100*with_tr//total}%)")
    print(f"Revisor coverage:    {with_rv}/{total} ({100*with_rv//total}%)")


if __name__ == "__main__":
    main()
