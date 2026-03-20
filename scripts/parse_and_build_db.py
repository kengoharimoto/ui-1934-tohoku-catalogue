#!/usr/bin/env python3
"""
Parse OCR text files from the Tohoku Catalogue and build a SQLite database.

The catalog is printed in two-column format. OCR interleaves both columns
line by line, making block-level parsing unreliable. We use a page-level
approach: find all entry numbers, find all Sanskrit title fragments,
and assign fragments to entries by proximity.
"""

import re, sqlite3, csv, shutil
from pathlib import Path

SCRIPT_DIR  = Path(__file__).parent
CATALOG_DIR = SCRIPT_DIR.parent
OCR_DIR     = CATALOG_DIR / "tohoku_ocr_pages"
DB_TMP      = Path("/tmp/tohoku_catalogue.db")
DB_PATH     = CATALOG_DIR / "tohoku_catalogue.db"
CSV_PATH    = CATALOG_DIR / "tohoku_catalogue.csv"

# ── Cleaning ───────────────────────────────────────────────────────────────────
OCR_JUNK = re.compile(r'[|©@°•·\u25cb\u25cf\u25aa]')

def clean(s):
    s = OCR_JUNK.sub(' ', s)
    s = re.sub(r'\s+', ' ', s).strip()
    return s

# ── Key patterns ───────────────────────────────────────────────────────────────
# Valid Tohoku entry number (1-4600), not a cross-reference
RE_ENTRY_LINE = re.compile(r'\bNo\.\s*(\d{1,4})\b')

RE_FOLIO = re.compile(
    # Volume letter(s), dot, folio-start (digits+letter, OCR may confuse 1/l),
    # dash of various styles, folio-end, optional closing bracket/quote
    r'\[([A-Za-z]{1,6}[a-z]?\.\s*'           # volume (e.g. "Ba.", "Pha.")
    r'[\dOlIo]{1,4}[ab][\'`\u2019]?\s*'      # folio start: digits (OCR: O/l/I=0/1), a/b
    r'[—\-–]{1,3}\s*'                         # dash
    r'[\dOlIo]{1,4}[ab][\'`\u2019]?'         # folio end
    r')\]?[\'"`]?'                            # closing bracket (optional due to OCR)
)

RE_SECTION = re.compile(
    r'\b(BKAH[-\s]HGYUR|MDO[-\s]SDE|RGYUD|MNGON[-\s]PA|DPYOD[-\s]PA|'
    r'BSTOD[-\s]TSHOGS|SGRA[-\s]MDOG|SGRUB[-\s]THABS|BZHUGS[-\s]PA|'
    r'SKYES[-\s]RABS|DE[-\s]KHO[-\s]NA)\b',
    re.IGNORECASE
)

# Sanskrit title start patterns (more permissive)
SANSRIT_MARKER = re.compile(
    r'(?:^|[\s@©|°])((?:'
    r'Arya|Arya-|'
    r'Maha(?:yana|ya|yana-|sattva|parinirvana|bherih|vajra|samm|karu|maya|mudra|siddha)?|'
    r'Vajra(?:kila|pani|cched|tara|sattv|dhatu|bhairav|amrita)?|'
    r'Bodhi(?:sattva|chitta|patha|charya|paksa|bhadra)?|'
    r'Dharma(?:chakra|ketu|samgraha|dhatu|garbha|pala|sangiti|megha)?|'
    r'Prajn(?:a|aparamita|apara)?|'
    r'Sarva(?:buddha|tathagata|dharma|durgati|vairocana)?|'
    r'Tatha(?:gata|gatacinty|gataguhya)?|'
    r'Amita(?:bha|yus|prabha)?|'
    r'Vimala(?:kirti|prabha|kosa|mitra)?|'
    r'Manju(?:sri|shri|ghosa|vajra)?|'
    r'Avalo(?:kita|kitesvara)?|'
    r'Ratna(?:cuda|jali|ketu|guna|megha|kara|candra|mala)?|'
    r'Sukhavati|Buddhavatamsaka|Dharmacakra|Lankavatara|Samadhiraja|'
    r'Karunapundarika|Astasahasrika|Pancavimsatisahasrika|Satasahasrika|'
    r'Guhyasamaja|Cakrasamvara|Hevajra|Kalachakra|Kalacakra|'
    r'Hrdaya|Prajna|Sutra|Tantra|Sri-'
    r')[A-Za-z\u0100-\u017F\-\s]{3,120})',
    re.UNICODE | re.IGNORECASE
)

# Lines that are clearly NOT Sanskrit (Tibetan, Japanese, etc.)
TIBETAN_LINE = re.compile(
    r'\b(Hphags-pa|bya-ba|theg-pa|chen-pohi|shes-bya|mdo$|dpal-|rgyal-|'
    r'kyis|shus-pa|mdo\b|gyi|rnam|rang|byang|lhun|rtse|grub|bkah|mdos)',
    re.IGNORECASE
)

RE_TRANSLATOR = re.compile(r'(?:^|\s)T\.\s+([A-Z][A-Za-z\-\s,]{3,120}?)(?:\.|\Z)', re.MULTILINE)
RE_REVISER    = re.compile(r'(?:^|\s)R\.\s+([A-Z][A-Za-z\-\s,]{3,120}?)(?:\.|\Z)', re.MULTILINE)
RE_CROSSREF   = re.compile(
    r'\(([A-Z][a-z]?\.\s*No\.\s*\d+(?:\s*[;,]\s*[A-Z][a-z]?\.\s*No\.\s*\d+)*)\)'
)

_RE_CROSSREF_INLINE = re.compile(
    r'\([^)]{0,120}(?:K|Nj|Ac|Ak|Nc|De|AK|Bk|HK|WK|WL|ik|Ik|4k|lk|4c|ie)\s*\.\s*No[^)]*\)'
)
_RE_CROSSREF_SIMPLE = re.compile(
    r'\b(?:K|Nj|Ac|Ak|Nc|De|AK|Bk|HK|WK|WL|ik|Ik|4k|lk|4c|ie|Us|Uk|Kk|dk|ok|3k|fk|ik)\s*\.\s*No\.?\s*\d{1,4}\b',
    re.IGNORECASE
)
def strip_crossrefs(text):
    """Remove cross-reference patterns to avoid false entry-number matches."""
    text = _RE_CROSSREF_INLINE.sub('', text)
    text = _RE_CROSSREF_SIMPLE.sub('', text)
    return text

def find_entry_nos(lines):
    """Find (line_index, tohoku_number) for real entry headers.
    A line may contain TWO entry numbers (two-column header format).
    Strips cross-reference patterns before matching to avoid false positives.
    """
    results = []
    seen = set()  # avoid duplicates within a page
    for i, line in enumerate(lines):
        cl = clean(line)
        # Strip cross-references before scanning for entry numbers
        stripped = strip_crossrefs(cl)
        # Use findall to catch ALL entry numbers on one line
        matches = RE_ENTRY_LINE.findall(stripped)
        for m in matches:
            no = int(m)
            if 1 <= no <= 4600 and no not in seen:
                results.append((i, no))
                seen.add(no)
    return results

def find_sanskrit_fragments(lines):
    """Find (line_index, fragment_text) for Sanskrit title fragments."""
    results = []
    for i, line in enumerate(lines):
        cl = clean(line)
        m = SANSRIT_MARKER.search(cl)
        if m:
            frag = m.group(1).strip()
            # Filter out obvious noise
            if len(frag) > 5 and not TIBETAN_LINE.search(frag):
                results.append((i, frag))
    return results

def assemble_sanskrit(lines, start_i, frag):
    """
    Given a fragment that ends with '-', look forward for continuation.
    Returns the assembled title.
    """
    if not frag.endswith('-'):
        return frag
    # Search the next 8 lines for a continuation
    for j in range(start_i + 1, min(start_i + 9, len(lines))):
        cont = clean(lines[j]).strip()
        # Skip empty, Tibetan, or new-entry lines
        if not cont:
            continue
        if TIBETAN_LINE.search(cont):
            continue
        if re.search(r'\bNo\.\s*\d{1,4}\b', cont):
            break  # hit next entry number, stop
        # Check if it looks like a Sanskrit continuation
        # (starts lowercase or with a known continuation pattern)
        if re.match(r'^[a-z]', cont) or re.match(r'^(echa|ama|ana|itra|nama|sutra|tantra|stra)', cont):
            # Take just the Sanskrit-looking part (before any garbage)
            # Remove cross-ref noise
            cont = re.sub(r'\([^)]{0,60}\)', '', cont)
            # Take up to the first period
            cont = re.split(r'\.\s+(?=[A-Z])', cont)[0].strip()
            frag = frag + cont
            if not frag.endswith('-'):
                break
    # Clean up spacing around hyphens
    frag = re.sub(r'\s*-\s*', '-', frag)
    frag = re.sub(r'-{2,}', '-', frag)
    return frag

def score_sanskrit(s):
    """Score a Sanskrit title candidate. Higher = better."""
    if not s:
        return 0
    score = len(s)
    # Bonus for common Sanskrit suffixes
    if re.search(r'(sutra|sūtra|tantra|nirdesa|pariprecha|stotra|kārikā|karika|bhasya|gatha|stra)$', s, re.IGNORECASE):
        score += 30
    # Penalty for trailing hyphen (incomplete)
    if s.endswith('-'):
        score -= 20
    # Penalty for embedded numbers
    if re.search(r'\d{3}', s):
        score -= 50
    # Penalty for embedded garbage
    if re.search(r'[<>{}\[\]\\]', s):
        score -= 100
    return score

def parse_page(text):
    """Parse one OCR page, returning list of entry dicts and the section name."""
    lines = text.splitlines()

    # Section header
    section = None
    for line in lines:
        sm = RE_SECTION.search(line)
        if sm:
            section = sm.group(1).upper().replace(' ', '-')
            break

    # Find all entry-number positions
    entry_positions = find_entry_nos(lines)
    if not entry_positions:
        return [], section

    # Find all Sanskrit fragments
    skt_fragments = find_sanskrit_fragments(lines)

    # Build per-entry data
    entries = {}
    for pos_i, (line_i, no) in enumerate(entry_positions):
        # Block: from this entry's line to next entry (or end of page)
        block_start = line_i
        block_end   = entry_positions[pos_i + 1][0] if pos_i + 1 < len(entry_positions) else len(lines)
        block_lines = lines[block_start:block_end]
        block       = "\n".join(block_lines)

        e = {
            "no":          no,
            "section":     section or "",
            "folio":       "",
            "sanskrit":    "",
            "translators": "",
            "revisers":    "",
            "cross_refs":  "",
            "raw_block":   re.sub(r'\s+', ' ', clean(block)).strip()[:2000],
            "_line_i":     line_i,
        }

        # Folio
        fm = RE_FOLIO.search(block)
        if fm:
            e["folio"] = fm.group(1).strip()

        # Translators
        tm = RE_TRANSLATOR.search(block)
        if tm:
            val = clean(tm.group(1))
            if not TIBETAN_LINE.search(val) and len(val) > 3:
                e["translators"] = val[:120]

        # Revisers
        rm = RE_REVISER.search(block)
        if rm:
            val = clean(rm.group(1))
            if not TIBETAN_LINE.search(val) and len(val) > 3:
                e["revisers"] = val[:120]

        # Cross-refs
        refs = RE_CROSSREF.findall(block)
        if refs:
            e["cross_refs"] = "; ".join(r.strip() for r in refs[:6])

        entries[no] = e

    # Assign Sanskrit titles using a two-column-aware strategy.
    #
    # The catalog is in two columns. The OCR interleaves them line by line.
    # Entry headers often share a single OCR line (e.g., "No.173 ... No.176 ...").
    # Between each pair of shared-line headers, there are typically TWO Sanskrit
    # titles — one for each column. We assign them in order: the first Sanskrit
    # fragment (top-to-bottom) goes to the LOWER-numbered entry (left column),
    # the second fragment goes to the HIGHER-numbered entry (right column).
    #
    # Group entries by their OCR line, preserving the pair structure.
    from collections import defaultdict
    entries_by_line = defaultdict(list)
    for line_i, no in entry_positions:
        entries_by_line[line_i].append(no)
    # Sort each group so lower numbers come first (= left column)
    for line_i in entries_by_line:
        entries_by_line[line_i].sort()
    # ordered list of (line_i, [sorted nos]) groups
    header_groups = sorted(entries_by_line.items())  # sorted by line

    # For each Sanskrit fragment, determine which "slot" it falls into
    # Slot = (group_index, column_index within group)
    # Fragments are ordered top-to-bottom; within each inter-group gap,
    # they alternate left→right column.

    # Build a flat list of (line_i, no) in page order, preserving column order
    # (lower no = left column, appears first; higher no = right column)
    flat_entries_ordered = []
    for line_i, nos in header_groups:
        for no in nos:
            flat_entries_ordered.append((line_i, no))

    # For each fragment, find which "entry slot" it maps to using this scheme:
    # The fragment is between header group G and G+1 (or after last group).
    # The N-th fragment in that gap → assign to the N-th unassigned entry in
    # the groups before it (respecting column order).
    assigned_count = defaultdict(int)  # no → how many titles assigned so far

    for frag_i, frag in skt_fragments:
        # Find the last header group that is AT OR BEFORE this fragment
        preceding_groups = [(li, nos) for li, nos in header_groups if li <= frag_i]
        if not preceding_groups:
            continue
        last_group_line, last_group_nos = preceding_groups[-1]

        # Count how many Sanskrit titles have already been assigned to entries
        # in this "section" (from last_group_line to next group or end of page)
        # within the current group, we have 1 or 2 entries (left/right column)
        # Assign in order: first frag → first (lower) entry, second → second (higher)
        n_in_group = len(last_group_nos)
        # Count how many frags we've already processed that mapped to this same group
        group_frags_so_far = sum(assigned_count.get(no, 0) for no in last_group_nos)
        col_idx = group_frags_so_far % n_in_group  # 0 = left column, 1 = right
        assigned_no = last_group_nos[col_idx]

        # Assemble the full title
        full_title = assemble_sanskrit(lines, frag_i, frag)
        full_title = re.sub(r'\s*\([^)]{0,80}\)\s*', ' ', full_title).strip()
        full_title = re.sub(r'[©@|°]+', '', full_title).strip()
        full_title = re.sub(r'\s+', ' ', full_title).strip()

        if len(full_title) < 8:
            continue

        e = entries.get(assigned_no)
        if e is None:
            continue

        if score_sanskrit(full_title) > score_sanskrit(e.get("sanskrit", "")):
            e["sanskrit"] = full_title
            assigned_count[assigned_no] += 1
        continue  # (skip the old code below)

        # Assemble the full title (join hyphenated parts)
        full_title = assemble_sanskrit(lines, frag_i, frag)
        # Clean it up
        full_title = re.sub(r'\s*\([^)]{0,80}\)\s*', ' ', full_title).strip()
        full_title = re.sub(r'[©@|°]+', '', full_title).strip()
        full_title = re.sub(r'\s+', ' ', full_title).strip()

        if len(full_title) < 8:
            continue

        e = entries.get(assigned_no)
        if e is None:
            continue

        # Keep the better (higher-scoring) Sanskrit title
        if score_sanskrit(full_title) > score_sanskrit(e.get("sanskrit", "")):
            e["sanskrit"] = full_title

    return list(entries.values()), section

# ── Process all pages ──────────────────────────────────────────────────────────
pages = sorted(OCR_DIR.glob("page_*.txt"))
print(f"Processing {len(pages)} OCR pages...")

all_entries = {}
current_sec = ""

for page_path in pages:
    text = page_path.read_text(encoding="utf-8", errors="replace")
    entries, page_sec = parse_page(text)
    if page_sec:
        current_sec = page_sec

    for e in entries:
        no = e["no"]
        if not e["section"]:
            e["section"] = current_sec

        if no not in all_entries:
            all_entries[no] = e
        else:
            ex = all_entries[no]
            for field in ("section", "folio", "translators", "revisers", "cross_refs"):
                if not ex[field] and e[field]:
                    ex[field] = e[field]
                elif e[field] and len(e[field]) > len(ex[field]):
                    ex[field] = e[field]
            # Sanskrit: keep higher-scoring
            if score_sanskrit(e.get("sanskrit","")) > score_sanskrit(ex.get("sanskrit","")):
                ex["sanskrit"] = e["sanskrit"]

print(f"Extracted {len(all_entries)} unique entries")
with_skt = sum(1 for e in all_entries.values() if e.get("sanskrit"))
print(f"  with Sanskrit titles: {with_skt} ({100*with_skt//max(len(all_entries),1)}%)")

# ── SQLite ─────────────────────────────────────────────────────────────────────
DB_TMP.unlink(missing_ok=True)
conn = sqlite3.connect(DB_TMP)
cur  = conn.cursor()
cur.executescript("""
CREATE TABLE entries (
    tohoku_no    INTEGER PRIMARY KEY,
    section      TEXT,
    folio        TEXT,
    sanskrit     TEXT,
    translators  TEXT,
    revisers     TEXT,
    cross_refs   TEXT,
    raw_block    TEXT
);
CREATE INDEX idx_sanskrit ON entries (sanskrit COLLATE NOCASE);
CREATE INDEX idx_section  ON entries (section);
""")

rows = [(e["no"], e["section"], e["folio"], e.get("sanskrit",""),
         e["translators"], e["revisers"], e["cross_refs"], e["raw_block"])
        for no in sorted(all_entries) for e in [all_entries[no]]]

cur.executemany("INSERT OR REPLACE INTO entries VALUES (?,?,?,?,?,?,?,?)", rows)
conn.commit()
conn.close()
shutil.copy2(DB_TMP, DB_PATH)
print(f"SQLite: {DB_PATH}")

# ── CSV ────────────────────────────────────────────────────────────────────────
with open(CSV_PATH, "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["tohoku_no", "section", "folio", "sanskrit",
                "translators", "revisers", "cross_refs"])
    for no in sorted(all_entries):
        e = all_entries[no]
        w.writerow([e["no"], e["section"], e["folio"], e.get("sanskrit",""),
                    e["translators"], e["revisers"], e["cross_refs"]])
print(f"CSV:    {CSV_PATH}")

# ── Sample check ───────────────────────────────────────────────────────────────
conn = sqlite3.connect(DB_TMP)
cur  = conn.cursor()
print("\nSample entries (Nos 155-180):")
cur.execute("""
    SELECT tohoku_no, section, folio, sanskrit, translators
    FROM entries WHERE tohoku_no BETWEEN 155 AND 180
    ORDER BY tohoku_no
""")
for row in cur.fetchall():
    print(f"  {row[0]:4d}  {row[2]:<22}  {row[3][:70]}")
conn.close()
print(f"\n{len(rows)} total entries.")
