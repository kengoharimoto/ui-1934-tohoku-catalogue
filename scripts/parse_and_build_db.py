#!/usr/bin/env python3
"""
Parse Google Vision OCR JSON files from the Tohoku Catalogue and build a SQLite database.

This version uses the catalog's circled field-number markers (①②③④⑤⑦⑧) as
explicit anchors for field extraction, supplemented by content-type heuristics
for entries where markers are absent or ambiguous in the OCR.

Catalog field-marker mapping
────────────────────────────
  ① (or ༠ bullet): Tibetan script title
  ②              : Wylie / Roman transliteration of Tibetan title
  ③              : Japanese / Chinese title
  ④              : Sanskrit title (IAST)
  ⑤              : Cross-references (incl. Taisho Tripitaka numbers)
  ⑦              : Tibetan translator  (T.)
  ⑧              : Reviser             (R.)

Vision OCR renders the circled markers as either:
  (a) the actual Unicode circled digit (①②③④⑤⑦⑧, U+2460–U+2467)
  (b) a plain ASCII digit in a very narrow block (x_width < 0.06)

Database columns
─────────────────
  tohoku_no, section, folio, tibetan, tibetan_wyl, japanese,
  sanskrit, cross_refs, translators, revisers, raw_block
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

# ── Column geometry ─────────────────────────────────────────────────────────────
COL_SPLIT = 0.48   # blocks whose normalised x-centre < COL_SPLIT → left column

# ── Field marker tables ─────────────────────────────────────────────────────────
MARKER_TO_FIELD = {
    '①': 'tibetan',      '1': 'tibetan',      '༠': 'tibetan',
    '②': 'wylie',        '2': 'wylie',
    '③': 'japanese',     '3': 'japanese',
    '④': 'sanskrit',     '4': 'sanskrit',
    '⑤': 'cross_refs',   '5': 'cross_refs',
    '⑦': 'translators',  '7': 'translators',
    '⑧': 'revisers',     '8': 'revisers',
}

# Matches a standalone marker block (entire block is a single marker glyph + optional '.')
RE_STANDALONE_MARKER = re.compile(
    r'^[①②③④⑤⑦⑧༠]\.?$'        # Unicode circled digits
    r'|^[12345]\.?$'               # plain digits 1-5
    r'|^[78]\.?$'                  # plain digits 7-8 (translator / revisor)
)

# Matches an inline Unicode marker at the very start of a content block
# e.g. "④ Vinaya-vastu." → field='sanskrit', remainder='Vinaya-vastu.'
# (Plain digits NOT used here — too ambiguous inside content text)
RE_INLINE_MARKER = re.compile(r'^([①②③④⑤⑦⑧༠])\s+(.*)', re.DOTALL)

# Strips "No. N. [ folio ]" prefix from a block, returning whatever trails it
RE_AFTER_HEADER = re.compile(
    r'(?:^|.*?)No\.\s*\d{1,4}\s*[.\[].{0,120}?[\]\^]\s*(.*)',
    re.DOTALL
)

# ── Structural regexes ──────────────────────────────────────────────────────────
RE_ENTRY = re.compile(r'\bNo\.\s*(\d{1,4})\s*[.\[]')

RE_FOLIO = re.compile(
    # Vision OCR inserts spaces between tokens: "[ Ka . 1b ' — 311a ]"
    # Superscript line numbers may follow a/b  (e.g. 20b7, 393a³)
    r'\[\s*([A-Za-z]{1,6}[a-z]?\s*\.\s*'           # volume: "Ka.", "Pha."
    r'[\dOlIo]{1,4}\s*[ab]\s*[\dOlIo]?\s*'          # folio-start (+ optional line no)
    r'[\'`\u2019\*\u2032\^\"\u00b9\u00b2\u00b3\u2070-\u2079]?\s*'
    r'[—\-–]{1,3}\s*'                                # dash
    r'[\dOlIo]{1,4}\s*[ab]\s*[\dOlIo]?\s*'          # folio-end
    r'[\'`\u2019\*\u2032\^\"\u00b9\u00b2\u00b3\u2070-\u2079]?'
    r')\s*[\]\^]'
)

RE_SECTION = re.compile(
    r'\b(BKAH[-\s]HGYUR|MDO[-\s]SDE|RGYUD|MNGON[-\s]PA|DPYOD[-\s]PA|'
    r'BSTOD[-\s]TSHOGS|SGRA[-\s]MDOG|SGRUB[-\s]THABS|BZHUGS[-\s]PA|'
    r'SKYES[-\s]RABS|DE[-\s]KHO[-\s]NA)\b',
    re.IGNORECASE
)

RE_TRANSLATOR = re.compile(
    r'(?:^|\s)T\.\s+([A-Z][A-Za-z\-\s,\u0100-\u017F]{3,120}?)(?=\s*[.;(]|\Z)',
    re.MULTILINE
)
RE_REVISER = re.compile(
    r'(?:^|\s)R\.\s+([A-Z][A-Za-z\-\s,\u0100-\u017F]{3,120}?)(?=\s*[.;(]|\Z)',
    re.MULTILINE
)
RE_CROSSREF = re.compile(
    r'\(([A-Z][a-z]?\.\s*No\.\s*\d+(?:\s*[;,]\s*[A-Z][a-z]?\.\s*No\.\s*\d+)*)\)'
)

# Sanskrit heuristic: starts with a known IAST prefix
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

RE_WYLIE = re.compile(
    r'\b(Hphags|hphags|bkah|bstan|chos|mdo|rgyud|dpal|grub|thabs|'
    r'chen[-\s]po|theg[-\s]pa|shes[-\s]bya|bya[-\s]ba|pa[-\s]chen)\b',
    re.IGNORECASE
)
RE_CJK        = re.compile(r'[\u3000-\u9FFF\u4E00-\u9FFF\u3040-\u309F\u30A0-\u30FF\uF900-\uFAFF]')
RE_TBET_SCRIPT = re.compile(r'[\u0F00-\u0FFF]')
RE_JUNK       = re.compile(r'[|©@°•·\u25cb\u25cf\u25aa\u2460-\u2473⑤⑦]')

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
    """Remove junk chars (incl. circled digits) and normalise whitespace."""
    s = RE_JUNK.sub(' ', s)
    s = re.sub(r'\s+', ' ', s).strip()
    return s

def clean_field(s):
    """Strip leading field-marker glyphs and normalise whitespace in field content."""
    # Remove any leading circled digit or its ASCII equivalent that may have slipped in
    s = re.sub(r'^[①②③④⑤⑦⑧༠\u2460-\u2473]\s*', '', s)
    s = re.sub(r'[①②③④⑤⑦⑧\u2460-\u2473]', ' ', s)
    s = RE_JUNK.sub(' ', s)
    s = re.sub(r'\s+', ' ', s).strip()
    return s

# ── Vision JSON helpers ─────────────────────────────────────────────────────────
def block_text(block):
    """Reconstruct text from a Vision API block (spaces between words)."""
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
    """Load every JSON batch and return {page_number: [block_dicts]}."""
    pages = {}
    for jf in sorted(glob.glob(str(JSON_DIR / 'output-*.json'))):
        with open(jf, encoding='utf-8') as f:
            data = json.load(f)
        for response in data['responses']:
            ctx  = response.get('context', {})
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
                    col   = 'L' if x_ctr < COL_SPLIT else 'R'
                    blocks_out.append({
                        'text':  txt,
                        'col':   col,
                        'y_min': y_min,
                        'y_max': y_max,
                        'x_min': x_min,
                        'x_max': x_max,
                    })
            pages[pnum] = blocks_out
    return pages

# ── Sanskrit helpers ────────────────────────────────────────────────────────────
def score_sanskrit(s):
    if not s:
        return 0
    score = len(s)
    if re.search(
        r'(sūtra|sutra|tantra|nirdeśa|nirdesa|paripṛcchā|pariprccha|'
        r'stotra|kārikā|karika|bhāṣya|bhasya|gāthā|gatha|ādi|ākhyā)[\.\s]?$',
        s, re.IGNORECASE
    ):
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

# ── Entry extraction from one column ───────────────────────────────────────────
def extract_entries_from_column(col_blocks):
    """
    Process one column's blocks top-to-bottom.
    Primary method: field-marker state machine.
    Fallback:       content-type heuristics for fields still empty after primary pass.
    """
    entries      = {}
    current_no   = None
    current_blks = []

    def flush(no, blks):
        if no is None or not blks:
            return

        raw       = ' '.join(b['text'] for b in blks)
        raw_clean = re.sub(r'\s+', ' ', clean(raw)).strip()[:2000]

        e = {
            'no':          no,
            'section':     '',
            'folio':       '',
            'tibetan':     '',   # field ①
            'tibetan_wyl': '',   # field ②
            'japanese':    '',   # field ③
            'sanskrit':    '',   # field ④
            'cross_refs':  '',   # field ⑤
            'translators': '',   # field ⑦
            'revisers':    '',   # field ⑧
            'raw_block':   raw_clean,
        }

        # ── Section ─────────────────────────────────────────────────────────────
        sm = RE_SECTION.search(raw)
        if sm:
            e['section'] = sm.group(1).upper().replace(' ', '-')

        # ── Folio (look in header block first, then full text) ───────────────────
        folio_str = ''
        for b in blks[:5]:
            fm = RE_FOLIO.search(b['text'])
            if fm:
                raw_fol = fm.group(1).strip()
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

        # ────────────────────────────────────────────────────────────────────────
        # PRIMARY: field-marker state machine
        # Traverse blocks; a marker block sets the active field, subsequent
        # content blocks are assigned to that field.
        # ────────────────────────────────────────────────────────────────────────
        current_field = None
        buckets = defaultdict(list)

        for b in blks:
            txt_raw = b['text']
            txt     = txt_raw.strip()
            x_width = b['x_max'] - b['x_min']

            # ── Standalone marker block (single glyph, very narrow) ─────────────
            if RE_STANDALONE_MARKER.match(txt) and x_width < 0.06:
                field = MARKER_TO_FIELD.get(txt)
                if field:
                    current_field = field
                continue   # never assign tiny marker blocks as content

            # ── Inline Unicode marker at block start: "④ Vinaya-vastu." ─────────
            m = RE_INLINE_MARKER.match(txt)
            if m:
                field = MARKER_TO_FIELD.get(m.group(1))
                if field:
                    current_field = field
                    txt = m.group(2).strip()

            # ── Entry header block: skip its "No. N. [folio]" part, but extract
            #    any trailing field content (e.g. "No. 170. [folio] ༠ Tibetan…")
            if RE_ENTRY.search(strip_crossrefs(clean(txt))):
                m_ah = RE_AFTER_HEADER.match(txt)
                if m_ah:
                    trailing = m_ah.group(1).strip()
                    if trailing:
                        # Check for inline marker in the trailing portion
                        m_im = RE_INLINE_MARKER.match(trailing)
                        if m_im:
                            field = MARKER_TO_FIELD.get(m_im.group(1))
                            if field:
                                current_field = field
                                tail = m_im.group(2).strip()
                                if tail:
                                    buckets[current_field].append(tail)
                        elif RE_TBET_SCRIPT.search(trailing):
                            # Tibetan text directly after folio → field ①
                            buckets['tibetan'].append(trailing)
                continue

            # ── Assign to active field bucket ───────────────────────────────────
            if current_field and txt:
                buckets[current_field].append(txt)

        # Populate entry from buckets
        if buckets['tibetan']:
            e['tibetan']     = clean_field(' '.join(buckets['tibetan']))[:400]
        if buckets['wylie']:
            e['tibetan_wyl'] = clean_field(' '.join(buckets['wylie']))[:300]
        if buckets['japanese']:
            e['japanese']    = clean_field(' '.join(buckets['japanese']))[:300]
        if buckets['sanskrit']:
            # Check for Sanskrit title split across field ③ → ④ boundary.
            # Applies only when ③ bucket contains NO CJK (i.e. it has a Sanskrit
            # prefix that was mis-assigned to field ③) and ④ bucket starts with
            # a lowercase continuation (the title was hyphenated across blocks).
            jpn_raw = ' '.join(buckets['japanese'])
            skt_raw = ' '.join(buckets['sanskrit'])
            if (jpn_raw and skt_raw
                    and not RE_CJK.search(jpn_raw)
                    and SANSRIT_START.search(jpn_raw)
                    and re.match(r'^[a-zāīūṃḥṅñṭḍśṣṛ\u0100-\u017F]', skt_raw.strip())):
                merged = clean_field(jpn_raw + skt_raw)
                merged = strip_crossrefs(merged)
                merged = re.sub(r'\s*\([^)]{0,120}\)\s*', ' ', merged)
                merged = re.sub(r'\s+', ' ', merged).strip()
                if score_sanskrit(merged) > score_sanskrit(clean_field(skt_raw)):
                    buckets['sanskrit'] = [merged]
                    buckets['japanese'] = []
                    e['japanese'] = ''   # clear the already-assigned japanese field

            skt = clean_field(' '.join(buckets['sanskrit']))
            skt = strip_crossrefs(skt)
            skt = re.sub(r'\s*\([^)]{0,120}\)\s*', ' ', skt)
            skt = re.sub(r'\s+', ' ', skt).strip()
            # Quality gate: >= 8 IAST chars, positive score, no CJK contamination
            if (len(re.findall(r'[A-Za-z\u0100-\u017F]', skt)) >= 8
                    and score_sanskrit(skt) >= 0
                    and not RE_CJK.search(skt)):
                e['sanskrit'] = skt[:300]
        if buckets['cross_refs']:
            e['cross_refs']  = clean_field(' '.join(buckets['cross_refs']))[:300]
        if buckets['translators']:
            e['translators'] = clean_field(' '.join(buckets['translators']))[:200]
        if buckets['revisers']:
            e['revisers']    = clean_field(' '.join(buckets['revisers']))[:200]

        # ────────────────────────────────────────────────────────────────────────
        # SANITY CHECKS: fix obvious marker misassignments
        # ────────────────────────────────────────────────────────────────────────

        # If tibetan_wyl field got CJK chars (marker ② OCR'd on a Japanese block),
        # move it to japanese and clear tibetan_wyl.
        if e['tibetan_wyl'] and RE_CJK.search(e['tibetan_wyl']):
            if not e['japanese']:
                e['japanese'] = e['tibetan_wyl']
            e['tibetan_wyl'] = ''

        # If japanese field has no CJK but looks like IAST Sanskrit, move to sanskrit.
        if e['japanese'] and not RE_CJK.search(e['japanese']) and SANSRIT_START.search(e['japanese']):
            if not e['sanskrit']:
                e['sanskrit'] = e['japanese']
            e['japanese'] = ''

        # If sanskrit field contains / starts with translator pattern (T. Name):
        # extract translator and clean the Sanskrit title.
        if e['sanskrit'] and re.search(r'\bT\.\s+[A-Z]', e['sanskrit']):
            tm = RE_TRANSLATOR.search(e['sanskrit'])
            if tm and not e['translators']:
                e['translators'] = clean(tm.group(1))[:120]
            # Remove translator portion (handles mid-title and whole-field cases)
            e['sanskrit'] = re.sub(r'\s*\bT\.\s+\S.*', '', e['sanskrit']).strip()
            # If nothing meaningful remains, clear the field entirely
            if len(re.findall(r'[A-Za-z\u0100-\u017F]', e['sanskrit'])) < 8:
                e['sanskrit'] = ''

        # ────────────────────────────────────────────────────────────────────────
        # FALLBACK: content-type heuristics for fields still empty after marker pass
        # ────────────────────────────────────────────────────────────────────────

        # ① Tibetan script: blocks containing Tibetan Unicode (U+0F00–U+0FFF)
        if not e['tibetan']:
            tbet_parts = []
            for b in blks:
                t = b['text']
                if not RE_TBET_SCRIPT.search(t):
                    continue
                # If this block also contains an entry header, strip it first
                m_ah = RE_AFTER_HEADER.match(t)
                if m_ah:
                    t = m_ah.group(1).strip()
                    # Strip leading ༠ / inline marker if present
                    m_im = RE_INLINE_MARKER.match(t)
                    if m_im:
                        t = m_im.group(2).strip()
                    elif t.startswith('༠'):
                        t = t[1:].strip()
                if t and RE_TBET_SCRIPT.search(t):
                    tbet_parts.append(t)
            if tbet_parts:
                e['tibetan'] = ' '.join(tbet_parts)[:400]

        # ② Wylie transliteration: Wylie keyword patterns, no Tibetan script
        if not e['tibetan_wyl']:
            wyl_parts = []
            for b in blks:
                t = b['text']
                if RE_WYLIE.search(t) and not RE_TBET_SCRIPT.search(t) and not RE_CJK.search(t):
                    tc = clean(t)
                    if len(tc) > 5:
                        wyl_parts.append(tc)
            if wyl_parts:
                e['tibetan_wyl'] = ' '.join(wyl_parts)[:300]

        # ③ Japanese / Chinese: blocks where CJK chars outnumber Latin letters
        if not e['japanese']:
            cjk_parts = []
            for b in blks:
                t         = b['text']
                cjk_cnt   = len(RE_CJK.findall(t))
                alpha_cnt = len(re.findall(r'[A-Za-z]', t))
                if cjk_cnt >= 2 and cjk_cnt >= alpha_cnt and not RE_TBET_SCRIPT.search(t):
                    tc = re.sub(r'[①-⑨\u2460-\u2473]', '', t).strip()
                    if len(tc) > 1:
                        cjk_parts.append(tc)
            if cjk_parts:
                e['japanese'] = ' '.join(cjk_parts)[:300]

        # ④ Sanskrit: SANSRIT_START prefix regex, highest-scoring block
        if not e['sanskrit']:
            best_skt   = ''
            best_score = 0
            for bi, b in enumerate(blks):
                t = b['text']
                if RE_TBET_SCRIPT.search(t) or RE_CJK.search(t):
                    continue
                m2 = SANSRIT_START.search(clean(t))
                if m2:
                    frag = m2.group(1).strip()
                    frag = re.sub(r'^[①-⑨⑩]\s*', '', frag).strip()
                    if len(frag) > 5:
                        full = assemble_sanskrit(blks, bi, frag)
                        full = re.sub(r'\s*\([^)]{0,80}\)\s*', ' ', full).strip()
                        full = re.sub(r'[©@|°\u2460-\u2473⑤⑦]+', '', full).strip()
                        full = re.sub(r'\s+', ' ', full).strip()
                        sc   = score_sanskrit(full)
                        if sc > best_score and len(full) >= 8:
                            best_skt   = full
                            best_score = sc
            e['sanskrit'] = best_skt

        # ⑦ Translators: T. pattern in raw text
        if not e['translators']:
            tm = RE_TRANSLATOR.search(raw)
            if tm:
                val = clean(tm.group(1))
                if not RE_WYLIE.search(val) and len(val) > 3:
                    e['translators'] = val[:120]

        # ⑧ Revisers: R. pattern in raw text
        if not e['revisers']:
            rm = RE_REVISER.search(raw)
            if rm:
                val = clean(rm.group(1))
                if not RE_WYLIE.search(val) and len(val) > 3:
                    e['revisers'] = val[:120]

        # ⑤ Cross-refs: parenthetical catalogue references
        if not e['cross_refs']:
            refs = RE_CROSSREF.findall(raw)
            if refs:
                e['cross_refs'] = '; '.join(r.strip() for r in refs[:6])

        entries[no] = e

    # ── Entry-detection loop ─────────────────────────────────────────────────────
    for b in col_blocks:
        txt     = b['text']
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

# ── Main processing ─────────────────────────────────────────────────────────────
print("Loading Vision OCR JSON files…")
pages = load_all_pages()
print(f"  {len(pages)} pages loaded")

all_entries = {}
current_sec = ''

for pnum in sorted(pages.keys()):
    page_blocks = pages[pnum]
    if not page_blocks:
        continue

    # Track section changes from full page text
    full_text = ' '.join(b['text'] for b in page_blocks)
    sm = RE_SECTION.search(full_text)
    if sm:
        current_sec = sm.group(1).upper().replace(' ', '-')

    # Split into columns, sorted top-to-bottom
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
                for field in ('section', 'folio', 'tibetan', 'tibetan_wyl', 'japanese',
                              'translators', 'revisers', 'cross_refs'):
                    if not ex[field] and e[field]:
                        ex[field] = e[field]
                    elif e[field] and len(e[field]) > len(ex[field]):
                        ex[field] = e[field]
                # Sanskrit: keep highest-scoring
                if score_sanskrit(e['sanskrit']) > score_sanskrit(ex['sanskrit']):
                    ex['sanskrit'] = e['sanskrit']

# ── Statistics ──────────────────────────────────────────────────────────────────
n = max(len(all_entries), 1)
with_tbt = sum(1 for e in all_entries.values() if e.get('tibetan'))
with_wyl = sum(1 for e in all_entries.values() if e.get('tibetan_wyl'))
with_jpn = sum(1 for e in all_entries.values() if e.get('japanese'))
with_skt = sum(1 for e in all_entries.values() if e.get('sanskrit'))
with_crf = sum(1 for e in all_entries.values() if e.get('cross_refs'))
with_fol = sum(1 for e in all_entries.values() if e.get('folio'))
with_trl = sum(1 for e in all_entries.values() if e.get('translators'))
with_rev = sum(1 for e in all_entries.values() if e.get('revisers'))

print(f"\nExtracted {len(all_entries)} unique entries")
print(f"  ① Tibetan script:   {with_tbt:5d}  ({100*with_tbt//n}%)")
print(f"  ② Tibetan (Wylie):  {with_wyl:5d}  ({100*with_wyl//n}%)")
print(f"  ③ Japanese/Chinese: {with_jpn:5d}  ({100*with_jpn//n}%)")
print(f"  ④ Sanskrit:         {with_skt:5d}  ({100*with_skt//n}%)")
print(f"  ⑤ Cross-refs:       {with_crf:5d}  ({100*with_crf//n}%)")
print(f"     Folio:            {with_fol:5d}  ({100*with_fol//n}%)")
print(f"  ⑦ Translators:      {with_trl:5d}  ({100*with_trl//n}%)")
print(f"  ⑧ Revisers:         {with_rev:5d}  ({100*with_rev//n}%)")

# ── SQLite ──────────────────────────────────────────────────────────────────────
DB_TMP.unlink(missing_ok=True)
conn = sqlite3.connect(DB_TMP)
cur  = conn.cursor()
cur.executescript("""
CREATE TABLE entries (
    tohoku_no    INTEGER PRIMARY KEY,
    section      TEXT,
    folio        TEXT,
    tibetan      TEXT,
    tibetan_wyl  TEXT,
    japanese     TEXT,
    sanskrit     TEXT,
    cross_refs   TEXT,
    translators  TEXT,
    revisers     TEXT,
    raw_block    TEXT
);
CREATE INDEX idx_tibetan     ON entries (tibetan     COLLATE NOCASE);
CREATE INDEX idx_tibetan_wyl ON entries (tibetan_wyl COLLATE NOCASE);
CREATE INDEX idx_japanese    ON entries (japanese    COLLATE NOCASE);
CREATE INDEX idx_sanskrit    ON entries (sanskrit    COLLATE NOCASE);
CREATE INDEX idx_section     ON entries (section);
""")

rows = [
    (e['no'], e['section'], e['folio'],
     e.get('tibetan',''), e.get('tibetan_wyl',''), e.get('japanese',''),
     e.get('sanskrit',''), e.get('cross_refs',''),
     e['translators'], e['revisers'], e['raw_block'])
    for no in sorted(all_entries)
    for e in [all_entries[no]]
]
cur.executemany("INSERT OR REPLACE INTO entries VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
conn.commit()
conn.close()
shutil.copy2(DB_TMP, DB_PATH)
print(f"\nSQLite: {DB_PATH}")

# ── CSV ─────────────────────────────────────────────────────────────────────────
with open(CSV_PATH, 'w', newline='', encoding='utf-8') as fh:
    w = csv.writer(fh)
    w.writerow(['tohoku_no', 'section', 'folio', 'tibetan', 'tibetan_wyl',
                'japanese', 'sanskrit', 'cross_refs', 'translators', 'revisers',
                'raw_block'])
    for no in sorted(all_entries):
        e = all_entries[no]
        w.writerow([
            e['no'], e['section'], e['folio'],
            e.get('tibetan',''), e.get('tibetan_wyl',''), e.get('japanese',''),
            e.get('sanskrit',''), e.get('cross_refs',''),
            e['translators'], e['revisers'], e.get('raw_block','')
        ])
print(f"CSV:    {CSV_PATH}")

# ── Sample check ─────────────────────────────────────────────────────────────────
conn = sqlite3.connect(DB_TMP)
cur  = conn.cursor()
print("\nSample entries (Nos 170–180):")
cur.execute("""
    SELECT tohoku_no, folio, tibetan, tibetan_wyl, japanese, sanskrit
    FROM entries WHERE tohoku_no BETWEEN 170 AND 180
    ORDER BY tohoku_no
""")
for row in cur.fetchall():
    print(f"  {row[0]:4d}  folio={row[1][:22]!r:<24}  skt={row[5][:50]!r}")
    if row[2]: print(f"        tbt={row[2][:60]!r}")
    if row[3]: print(f"        wyl={row[3][:60]!r}")
    if row[4]: print(f"        jpn={row[4][:50]!r}")
conn.close()
print(f"\n{len(rows)} total entries.")
