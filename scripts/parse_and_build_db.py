#!/usr/bin/env python3
"""
Parse Google Vision OCR JSON files from the Tohoku Catalogue and build a SQLite database.

Vision OCR provides bounding-box data, so we can cleanly separate the two-column
layout by x-coordinate (threshold ~0.48).  Each column is processed independently,
top-to-bottom, and all structured fields are extracted per entry.

Fields extracted
─────────────────
  tohoku_no    : Derge / Tohoku catalogue number (integer)
  section      : Kangyur / Tengyur section (e.g. MDO-SDE, RGYUD, …)
  folio        : Folio range, e.g. "Ma. 175a' — 239b"
  sanskrit     : Sanskrit title (IAST, field ④ in the catalog)
  tibetan_wyl  : Wylie transliteration of Tibetan title (field ②)
  japanese     : Japanese / Chinese title in kanji (field ③)
  translators  : Translator names (field T.)
  revisers     : Reviser names (field R.)
  cross_refs   : Cross-references to other catalogues
  raw_block    : Raw OCR text of the full entry block (fallback search)
"""

import re, json, glob, sqlite3, csv, shutil
from pathlib import Path
from collections import defaultdict

SCRIPT_DIR  = Path(__file__).parent
CATALOG_DIR = SCRIPT_DIR.parent
JSON_DIR    = CATALOG_DIR / "Ui_1934_200dpi_gray_q40_OCR"
DB_TMP      = Path("/tmp/tohoku_catalogue.db")
DB_PATH     = CATALOG_DIR / "tohoku_catalogue.db"
CSV_PATH    = CATALOG_DIR / "tohoku_catalogue.csv"

# ── Column geometry ────────────────────────────────────────────────────────────
COL_SPLIT   = 0.48   # normalised x: blocks whose centre < COL_SPLIT → left col

# ── Regex patterns ─────────────────────────────────────────────────────────────
RE_ENTRY   = re.compile(r'\bNo\.\s*(\d{1,4})\s*[.\[]')
RE_FOLIO   = re.compile(
    # Vision OCR inserts spaces between tokens: "[ Ka . 1b ' — 311a ]"
    # Superscript line numbers (e.g. 20b7, 393a³) appear after a/b.
    r'\[\s*([A-Za-z]{1,6}[a-z]?\s*\.\s*'           # volume: "Ka.", "Pha."
    r'[\dOlIo]{1,4}\s*[ab]\s*[\dOlIo]?\s*'         # folio-start (+ optional line no)
    r'[\'`\u2019\*\u2032\^\"\u00b9\u00b2\u00b3\u2070-\u2079]?\s*'  # optional superscripts/'
    r'[—\-–]{1,3}\s*'                               # dash (1-3: handles ——)
    r'[\dOlIo]{1,4}\s*[ab]\s*[\dOlIo]?\s*'         # folio-end (+ optional line no)
    r'[\'`\u2019\*\u2032\^\"\u00b9\u00b2\u00b3\u2070-\u2079]?'     # optional superscripts/'
    r')\s*[\]\^]'                                    # closing ] (or ^ before ])
)
RE_SECTION = re.compile(
    r'\b(BKAH[-\s]HGYUR|MDO[-\s]SDE|RGYUD|MNGON[-\s]PA|DPYOD[-\s]PA|'
    r'BSTOD[-\s]TSHOGS|SGRA[-\s]MDOG|SGRUB[-\s]THABS|BZHUGS[-\s]PA|'
    r'SKYES[-\s]RABS|DE[-\s]KHO[-\s]NA)\b',
    re.IGNORECASE
)
RE_TRANSLATOR = re.compile(r'(?:^|\s)T\.\s+([A-Z][A-Za-z\-\s,\u0100-\u017F]{3,120}?)(?=\s*[.;(]|\Z)', re.MULTILINE)
RE_REVISER    = re.compile(r'(?:^|\s)R\.\s+([A-Z][A-Za-z\-\s,\u0100-\u017F]{3,120}?)(?=\s*[.;(]|\Z)', re.MULTILINE)
RE_CROSSREF   = re.compile(
    r'\(([A-Z][a-z]?\.\s*No\.\s*\d+(?:\s*[;,]\s*[A-Z][a-z]?\.\s*No\.\s*\d+)*)\)'
)

# Sanskrit: starts with known prefixes, contains Latin + diacritics
SANSRIT_START = re.compile(
    r'(?<![A-Za-z])((?:'
    r'Ārya|Arya[\s-]|Mahā|Maha|Vajra|Bodhi|Dharma|Prajñā|Prajn|'
    r'Sarva|Tathā|Tatha|Amita|Vimala|Mañju|Manju|Avalo|Ratna|Śrī|Sri|'
    r'Sukhā|Sukha|Buddha|Dhāra|Dhara|Guhya|Cakra|Hevajra|Kāla|Kala|'
    r'Hṛdaya|Hrdaya|Ākāśa|Akasa|Ānanda|Ananda|Sāra|Sara|Veda|Nairātmya|Nairatmya|'
    r'Tri|Dvi|Eka|Pañca|Panca|Asta|Sapta|Nava|Dasa|Śata|Sata|Sāhasrika|'
    r'Pañca|Lańkā|Lanka|Samādhi|Samadhi|Karuṇā|Karuna|'
    r'Laghukāla|Vimala|Jñāna|Jnana'
    r')[A-Za-z\u0100-\u017F\s\-]{5,200})',
    re.UNICODE
)

# Lines that look like Wylie Tibetan transliteration
RE_WYLIE = re.compile(
    r'\b(Hphags|hphags|bkah|bstan|chos|mdo|rgyud|dpal|grub|thabs|'
    r'chen[-\s]po|theg[-\s]pa|shes[-\s]bya|bya[-\s]ba|pa[-\s]chen)\b',
    re.IGNORECASE
)

# Characters that are Japanese / Chinese
RE_CJK = re.compile(r'[\u3000-\u9FFF\u4E00-\u9FFF\u3040-\u309F\u30A0-\u30FF\uF900-\uFAFF]')

# Tibetan script Unicode block
RE_TBET_SCRIPT = re.compile(r'[\u0F00-\u0FFF]')

# Noise cleanup
RE_JUNK = re.compile(r'[|©@°•·\u25cb\u25cf\u25aa\u2460-\u2473⑤⑦]')

# Cross-ref stripping (to avoid false entry-number hits)
_RE_CREF_INLINE = re.compile(
    r'\([^)]{0,120}(?:K|Nj|Ac|Ak|Nc|De|AK|Bk|HK|WK|WL|Us|Uk)\s*\.\s*No[^)]*\)'
)
_RE_CREF_SIMPLE = re.compile(
    r'\b(?:K|Nj|Ac|Ak|Nc|De|AK|Bk|HK|WK|WL|Us|Uk)\s*\.\s*No\.?\s*\d{1,4}\b',
    re.IGNORECASE
)
def strip_crossrefs(t):
    t = _RE_CREF_INLINE.sub('', t)
    t = _RE_CREF_SIMPLE.sub('', t)
    return t

def clean(s):
    s = RE_JUNK.sub(' ', s)
    s = re.sub(r'\s+', ' ', s).strip()
    return s

# ── Vision JSON helpers ─────────────────────────────────────────────────────────
def block_text(block):
    """Reconstruct text from a Vision API block (with spaces between words)."""
    words = []
    for para in block['paragraphs']:
        for word in para['words']:
            words.append(''.join(sym['text'] for sym in word['symbols']))
    return ' '.join(words)

def block_bounds(block):
    """Return (x_min, y_min, x_max, y_max) in normalised coordinates."""
    verts = block['boundingBox'].get('normalizedVertices', [])
    if not verts:
        return 0.0, 0.0, 0.0, 0.0
    xs = [v.get('x', 0.0) for v in verts]
    ys = [v.get('y', 0.0) for v in verts]
    return min(xs), min(ys), max(xs), max(ys)

def load_all_pages():
    """Load every JSON batch and return {page_number: [blocks_sorted_by_column]}."""
    pages = {}    # page_num -> list of {text, col, y_min}
    for jf in sorted(glob.glob(str(JSON_DIR / 'output-*.json'))):
        with open(jf, encoding='utf-8') as f:
            data = json.load(f)
        for response in data['responses']:
            ctx = response.get('context', {})
            pnum = ctx.get('pageNumber')
            if pnum is None:
                continue
            fta = response.get('fullTextAnnotation', {})
            if not fta:
                pages[pnum] = []
                continue
            layout_pages = fta.get('pages', [])
            if not layout_pages:
                pages[pnum] = []
                continue
            blocks_out = []
            for layout_page in layout_pages:
                for block in layout_page.get('blocks', []):
                    txt = block_text(block)
                    if not txt.strip():
                        continue
                    x_min, y_min, x_max, y_max = block_bounds(block)
                    x_ctr = (x_min + x_max) / 2.0
                    col = 'L' if x_ctr < COL_SPLIT else 'R'
                    blocks_out.append({
                        'text': txt,
                        'col':  col,
                        'y_min': y_min,
                        'y_max': y_max,
                        'x_min': x_min,
                        'x_max': x_max,
                    })
            pages[pnum] = blocks_out
    return pages

# ── Entry extraction from a single column's block list ────────────────────────
def score_sanskrit(s):
    if not s:
        return 0
    score = len(s)
    if re.search(r'(sūtra|sutra|tantra|nirdeśa|nirdesa|paripṛcchā|pariprccha|stotra|kārikā|karika|bhāṣya|bhasya|gāthā|gatha|ādi|ākhyā)[\.\s]?$', s, re.IGNORECASE):
        score += 40
    if s.endswith('-'):
        score -= 20
    if re.search(r'\d{3}', s):
        score -= 50
    if re.search(r'[<>{}\[\]\\]', s):
        score -= 100
    return score

def assemble_sanskrit(blocks, start_idx, frag):
    """Join hyphenated Sanskrit across consecutive blocks."""
    if not frag.endswith('-'):
        return frag
    for bi in range(start_idx + 1, min(start_idx + 6, len(blocks))):
        cont = clean(blocks[bi]['text'])
        if not cont:
            continue
        # Stop if we hit a new entry
        if RE_ENTRY.search(strip_crossrefs(cont)):
            break
        if RE_TBET_SCRIPT.search(cont) or RE_WYLIE.search(cont):
            continue
        if re.match(r'^[a-zāīūṃḥṅñṭḍśṣṛ]', cont, re.UNICODE):
            cont = re.sub(r'\([^)]{0,60}\)', '', cont)
            cont = re.split(r'\.\s+(?=[A-Z\u0100-\u017F])', cont)[0].strip()
            frag = frag + cont
            if not frag.endswith('-'):
                break
    frag = re.sub(r'\s*-\s*', '-', frag)
    frag = re.sub(r'-{2,}', '-', frag)
    return frag

def extract_entries_from_column(col_blocks):
    """
    Given an ordered list of blocks from one column, extract entries.
    Returns list of entry dicts.
    """
    entries = {}
    current_no   = None
    current_blks = []   # blocks belonging to current_no

    def flush(no, blks):
        if no is None or not blks:
            return
        raw = ' '.join(b['text'] for b in blks)
        raw_clean = re.sub(r'\s+', ' ', clean(raw)).strip()[:2000]
        e = {
            'no':         no,
            'section':    '',
            'folio':      '',
            'sanskrit':   '',
            'tibetan_wyl': '',
            'japanese':   '',
            'translators': '',
            'revisers':   '',
            'cross_refs': '',
            'raw_block':  raw_clean,
        }

        # Section header
        sm = RE_SECTION.search(raw)
        if sm:
            e['section'] = sm.group(1).upper().replace(' ', '-')

        # Folio — also search each block individually (folio may be in header block)
        folio_str = ''
        for b in blks:
            fm = RE_FOLIO.search(b['text'])
            if fm:
                raw_fol = fm.group(1).strip()
                # Normalise spaces: "Ka . 1b ' — 311a" → "Ka. 1b'—311a"
                raw_fol = re.sub(r'\s*\.\s*', '.', raw_fol)
                raw_fol = re.sub(r'\s*([\'`\u2019\u2032])\s*', r'\1', raw_fol)
                raw_fol = re.sub(r'\s*([—\-–]+)\s*', r' \1 ', raw_fol)
                raw_fol = re.sub(r'\s+', ' ', raw_fol).strip()
                folio_str = raw_fol
                break
        if not folio_str:
            fm = RE_FOLIO.search(raw)
            if fm:
                folio_str = fm.group(1).strip()
        e['folio'] = folio_str

        # Translators
        tm = RE_TRANSLATOR.search(raw)
        if tm:
            val = clean(tm.group(1))
            if not RE_WYLIE.search(val) and len(val) > 3:
                e['translators'] = val[:120]

        # Revisers
        rm = RE_REVISER.search(raw)
        if rm:
            val = clean(rm.group(1))
            if not RE_WYLIE.search(val) and len(val) > 3:
                e['revisers'] = val[:120]

        # Cross-refs
        refs = RE_CROSSREF.findall(raw)
        if refs:
            e['cross_refs'] = '; '.join(r.strip() for r in refs[:6])

        # Japanese / Chinese title: blocks dominated by CJK characters
        cjk_parts = []
        for b in blks:
            txt = b['text']
            cjk_chars = len(RE_CJK.findall(txt))
            total_alpha = len(re.findall(r'[A-Za-z]', txt))
            # Only include if CJK chars outnumber Latin letters (avoids pure Wylie blocks)
            if cjk_chars >= 2 and cjk_chars >= total_alpha and not RE_TBET_SCRIPT.search(txt):
                txt_clean = re.sub(r'[①-⑨\u2460-\u2473]', '', txt).strip()
                if len(txt_clean) > 1:
                    cjk_parts.append(txt_clean)
        if cjk_parts:
            e['japanese'] = ' '.join(cjk_parts)[:300]

        # Wylie Tibetan transliteration: lines matching Wylie pattern, no Tibetan script
        wyl_parts = []
        for b in blks:
            txt = b['text']
            if RE_WYLIE.search(txt) and not RE_TBET_SCRIPT.search(txt) and not RE_CJK.search(txt):
                txt_clean = clean(txt)
                if len(txt_clean) > 5:
                    wyl_parts.append(txt_clean)
        if wyl_parts:
            e['tibetan_wyl'] = ' '.join(wyl_parts)[:300]

        # Sanskrit title: find best candidate across all blocks
        best_skt   = ''
        best_score = 0
        for bi, b in enumerate(blks):
            txt = b['text']
            if RE_TBET_SCRIPT.search(txt) or RE_CJK.search(txt):
                continue
            m = SANSRIT_START.search(clean(txt))
            if m:
                frag = m.group(1).strip()
                # Remove field-number prefix like "④ " or "⑤ "
                frag = re.sub(r'^[①-⑨⑩]\s*', '', frag).strip()
                if len(frag) > 5:
                    full = assemble_sanskrit(blks, bi, frag)
                    full = re.sub(r'\s*\([^)]{0,80}\)\s*', ' ', full).strip()
                    full = re.sub(r'[©@|°\u2460-\u2473⑤⑦]+', '', full).strip()
                    full = re.sub(r'\s+', ' ', full).strip()
                    sc = score_sanskrit(full)
                    if sc > best_score and len(full) >= 8:
                        best_skt   = full
                        best_score = sc
        e['sanskrit'] = best_skt

        entries[no] = e

    for b in col_blocks:
        txt = b['text']
        # Check for a new entry header
        stripped = strip_crossrefs(clean(txt))
        m = RE_ENTRY.search(stripped)
        if m:
            no = int(m.group(1))
            if 1 <= no <= 4600:
                flush(current_no, current_blks)
                current_no   = no
                current_blks = [b]
                continue
        if current_no is not None:
            current_blks.append(b)

    flush(current_no, current_blks)
    return list(entries.values())

# ── Main processing ────────────────────────────────────────────────────────────
print("Loading Vision OCR JSON files…")
pages = load_all_pages()
print(f"  {len(pages)} pages loaded")

all_entries = {}   # tohoku_no → entry dict
current_sec = ''

for pnum in sorted(pages.keys()):
    page_blocks = pages[pnum]
    if not page_blocks:
        continue

    # Detect section change from full-page text
    full_text = ' '.join(b['text'] for b in page_blocks)
    sm = RE_SECTION.search(full_text)
    if sm:
        current_sec = sm.group(1).upper().replace(' ', '-')

    # Split into left and right columns, sorted top-to-bottom
    left_blocks  = sorted([b for b in page_blocks if b['col'] == 'L'], key=lambda b: b['y_min'])
    right_blocks = sorted([b for b in page_blocks if b['col'] == 'R'], key=lambda b: b['y_min'])

    for col_blocks in (left_blocks, right_blocks):
        for e in extract_entries_from_column(col_blocks):
            no = e['no']
            if not e['section']:
                e['section'] = current_sec
            if no not in all_entries:
                all_entries[no] = e
            else:
                ex = all_entries[no]
                # Merge: prefer longer / non-empty values
                for field in ('section', 'folio', 'tibetan_wyl', 'japanese',
                              'translators', 'revisers', 'cross_refs'):
                    if not ex[field] and e[field]:
                        ex[field] = e[field]
                    elif e[field] and len(e[field]) > len(ex[field]):
                        ex[field] = e[field]
                # Sanskrit: keep highest-scoring
                if score_sanskrit(e['sanskrit']) > score_sanskrit(ex['sanskrit']):
                    ex['sanskrit'] = e['sanskrit']

print(f"Extracted {len(all_entries)} unique entries")
with_skt  = sum(1 for e in all_entries.values() if e.get('sanskrit'))
with_wyl  = sum(1 for e in all_entries.values() if e.get('tibetan_wyl'))
with_jpn  = sum(1 for e in all_entries.values() if e.get('japanese'))
with_fol  = sum(1 for e in all_entries.values() if e.get('folio'))
with_trl  = sum(1 for e in all_entries.values() if e.get('translators'))
print(f"  Sanskrit:           {with_skt:5d}  ({100*with_skt//max(len(all_entries),1)}%)")
print(f"  Tibetan (Wylie):    {with_wyl:5d}  ({100*with_wyl//max(len(all_entries),1)}%)")
print(f"  Japanese/Chinese:   {with_jpn:5d}  ({100*with_jpn//max(len(all_entries),1)}%)")
print(f"  Folio:              {with_fol:5d}  ({100*with_fol//max(len(all_entries),1)}%)")
print(f"  Translators:        {with_trl:5d}  ({100*with_trl//max(len(all_entries),1)}%)")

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
    tibetan_wyl  TEXT,
    japanese     TEXT,
    translators  TEXT,
    revisers     TEXT,
    cross_refs   TEXT,
    raw_block    TEXT
);
CREATE INDEX idx_sanskrit    ON entries (sanskrit    COLLATE NOCASE);
CREATE INDEX idx_japanese    ON entries (japanese    COLLATE NOCASE);
CREATE INDEX idx_tibetan_wyl ON entries (tibetan_wyl COLLATE NOCASE);
CREATE INDEX idx_section     ON entries (section);
""")

rows = [
    (e['no'], e['section'], e['folio'], e.get('sanskrit',''),
     e.get('tibetan_wyl',''), e.get('japanese',''),
     e['translators'], e['revisers'], e['cross_refs'], e['raw_block'])
    for no in sorted(all_entries)
    for e in [all_entries[no]]
]
cur.executemany("INSERT OR REPLACE INTO entries VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
conn.commit()
conn.close()
shutil.copy2(DB_TMP, DB_PATH)
print(f"\nSQLite: {DB_PATH}")

# ── CSV ────────────────────────────────────────────────────────────────────────
with open(CSV_PATH, 'w', newline='', encoding='utf-8') as fh:
    w = csv.writer(fh)
    w.writerow(['tohoku_no', 'section', 'folio', 'sanskrit', 'tibetan_wyl',
                'japanese', 'translators', 'revisers', 'cross_refs'])
    for no in sorted(all_entries):
        e = all_entries[no]
        w.writerow([e['no'], e['section'], e['folio'], e.get('sanskrit',''),
                    e.get('tibetan_wyl',''), e.get('japanese',''),
                    e['translators'], e['revisers'], e['cross_refs']])
print(f"CSV:    {CSV_PATH}")

# ── Sample check ───────────────────────────────────────────────────────────────
conn = sqlite3.connect(DB_TMP)
cur  = conn.cursor()
print("\nSample entries (Nos 170–180):")
cur.execute("""
    SELECT tohoku_no, folio, sanskrit, tibetan_wyl, japanese
    FROM entries WHERE tohoku_no BETWEEN 170 AND 180
    ORDER BY tohoku_no
""")
for row in cur.fetchall():
    print(f"  {row[0]:4d}  folio={row[1][:20]!r:<22}  skt={row[2][:50]!r}")
    if row[3]: print(f"        wyl={row[3][:70]!r}")
    if row[4]: print(f"        jpn={row[4][:60]!r}")
conn.close()
print(f"\n{len(rows)} total entries.")
