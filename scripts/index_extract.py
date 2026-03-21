#!/usr/bin/env python3
"""
Extract Sanskrit titles from the catalog's Sanskrit index (pages 782–820)
and use them to patch the SQLite database.

The index (梵語 = Sanskrit-language section) lists every text as:
    Title . Tohoku_number(s).
in a three-column layout per page.  Vision OCR preserves the column blocks
with accurate bounding-box x-coordinates, which we use to split columns and
process each independently (left → middle → right, top-to-bottom).

After extraction the script compares each index title to the existing
database entry and replaces it when the index title is clearly better
(more IAST characters, no OCR noise, or the existing field is empty).

Usage:
    python3 scripts/index_extract.py           # patch DB + CSV in place
    python3 scripts/index_extract.py --dry-run # show changes, don't write
    python3 scripts/index_extract.py --dump    # print all extracted (title, [nos])
"""

import re, json, glob, sqlite3, csv, shutil, argparse
from pathlib import Path
from collections import defaultdict

SCRIPT_DIR  = Path(__file__).parent
CATALOG_DIR = SCRIPT_DIR.parent
JSON_DIR    = CATALOG_DIR / "Ui_1934_200dpi_gray_q40_OCR"
DB_TMP      = Path("/tmp/tohoku_catalogue.db")
DB_PATH     = CATALOG_DIR / "tohoku_catalogue.db"
CSV_PATH    = CATALOG_DIR / "tohoku_catalogue.csv"

INDEX_FIRST_PAGE = 782
INDEX_LAST_PAGE  = 820

# Three-column split thresholds (normalised x-centre)
COL_L_MAX  = 0.38   # left column:   x_centre < 0.38
COL_R_MIN  = 0.64   # right column:  x_centre >= 0.64
# middle column: 0.38 <= x_centre < 0.64

# ── Vision JSON helpers ─────────────────────────────────────────────────────────
def block_text(block):
    words = []
    for para in block['paragraphs']:
        for word in para['words']:
            words.append(''.join(sym['text'] for sym in word['symbols']))
    return ' '.join(words)

def block_bounds(block):
    verts = block['boundingBox'].get('normalizedVertices', [])
    if not verts:
        return 0.0, 0.0, 0.0, 0.0
    xs = [v.get('x', 0.0) for v in verts]
    ys = [v.get('y', 0.0) for v in verts]
    return min(xs), min(ys), max(xs), max(ys)

def load_index_pages():
    """Return {page_num: [block_dicts]} for pages 782–820."""
    pages = {}
    for jf in sorted(glob.glob(str(JSON_DIR / 'output-*.json'))):
        with open(jf, encoding='utf-8') as f:
            data = json.load(f)
        for resp in data['responses']:
            ctx  = resp.get('context', {})
            pnum = ctx.get('pageNumber', 0)
            if not (INDEX_FIRST_PAGE <= pnum <= INDEX_LAST_PAGE):
                continue
            fta = resp.get('fullTextAnnotation', {})
            if not fta:
                pages[pnum] = []
                continue
            blocks_out = []
            for lp in fta.get('pages', []):
                for block in lp.get('blocks', []):
                    txt = block_text(block).strip()
                    if not txt:
                        continue
                    x0, y0, x1, y1 = block_bounds(block)
                    xctr = (x0 + x1) / 2.0
                    if xctr < COL_L_MAX:
                        col = 0   # left
                    elif xctr < COL_R_MIN:
                        col = 1   # middle
                    else:
                        col = 2   # right
                    blocks_out.append({'text': txt, 'col': col, 'y': y0})
            pages[pnum] = blocks_out
    return pages

# ── Entry parsing from a sequence of blocks ─────────────────────────────────────
RE_NUMS  = re.compile(r'\d+')
RE_NOISE = re.compile(
    # page numbers, section headers, stray CJK, very short fragments
    r'^[\d\s]*$'
    r'|^[第梵語著者名\u3000-\u9FFF]+$'
    r'|^cf\.$'
    r'|^[A-Z]$'           # lone letter section marker
)
# Number-like suffix: ". 123" or ". 123, 456" or numbers alone
RE_NUM_SUFFIX = re.compile(r'^([\d,\s]*(?:cf\.\s*\d+[\d,\s]*)*)\s*\.?\s*$')

def parse_entry_text(raw):
    """
    Parse all 'Title . number(s)' entries from a raw block string.
    Returns list of (title_str, [int, ...]) tuples.
    """
    # Collapse hyphen line-breaks: "word-\n continuati" → "word-continuati"
    text = re.sub(r'-\s+', '-', raw)
    # Normalise spaces
    text = re.sub(r'\s+', ' ', text).strip()

    results = []

    # Split on the separator pattern " . numbers" to find entry boundaries.
    # Strategy: find all occurrences of " . \d" and split around them.
    # Each "Title . numbers" unit may be followed by another.
    #
    # Regex: greedily capture title (starts uppercase or lowercase continuation),
    # then " . " then number(s), stopping before the next title.
    RE_ENTRY = re.compile(
        r'([A-ZÁĀĪŪŚṢṬḌṄÑṂḤṚ\u0100-\u017F][A-Za-z\u0100-\u017F\s\-\(\)]*?)'
        r'\s*\.\s+'
        r'((?:\d+(?:\s*,\s*(?:cf\.\s*)?\d+)*))'
        r'(?=\s*(?:[A-ZÁĀĪŪŚṢṬḌṄÑṂḤṚ]|$))',
        re.UNICODE
    )
    for m in RE_ENTRY.finditer(text):
        title = re.sub(r'\s+', ' ', m.group(1)).strip()
        nums  = [int(n) for n in RE_NUMS.findall(m.group(2))
                 if 1 <= int(n) <= 4569]
        if title and len(title) >= 4 and nums and title[0].isupper():
            results.append((title, nums))

    return results

def extract_sanskrit_index(pages):
    """
    Process all index pages, extracting {tohoku_no: sanskrit_title}.
    For a number that appears under multiple titles (same text can be
    listed in Kangyur and Tengyur with different forms), keep the first
    (earliest page / column).
    """
    index = {}   # tohoku_no -> title

    # Pending continuation: when a block ends with "-" it carries into next
    pending = {0: '', 1: '', 2: ''}

    for pnum in sorted(pages.keys()):
        page_blocks = pages[pnum]

        # Group blocks by column, sorted top-to-bottom
        cols = {0: [], 1: [], 2: []}
        for b in page_blocks:
            cols[b['col']].append(b)
        for c in cols:
            cols[c].sort(key=lambda b: b['y'])

        # Process left → middle → right
        for c in (0, 1, 2):
            col_text_parts = []
            for b in cols[c]:
                txt = b['text']
                if RE_NOISE.fullmatch(txt.strip()):
                    continue
                col_text_parts.append(txt)

            col_text = ' '.join(col_text_parts)
            # Prepend any pending continuation from previous page (unlikely but safe)
            if pending[c]:
                col_text = pending[c] + col_text
                pending[c] = ''

            for title, nums in parse_entry_text(col_text):
                for n in nums:
                    if n not in index:
                        index[n] = title

    return index

# ── Quality scoring ──────────────────────────────────────────────────────────────
RE_IAST = re.compile(r'[A-Za-z\u0100-\u017F]')
RE_JUNK_CHARS = re.compile(r'[#$%^&*<>{}\\|~@©°\u2460-\u2473⑤⑦\u3000-\u9FFF]')

def quality(title):
    """Higher is better. Returns (iast_count, junk_count_negated, length)."""
    if not title:
        return (0, 0, 0)
    iast = len(RE_IAST.findall(title))
    junk = len(RE_JUNK_CHARS.findall(title))
    return (iast, -junk, len(title))

def is_better(new_title, old_title):
    """True if new_title is clearly preferable to old_title."""
    q_new = quality(new_title)
    q_old = quality(old_title)
    if not old_title:
        return bool(new_title)
    # New must have more IAST characters and no more junk
    if q_new[0] > q_old[0] and q_new[1] >= q_old[1]:
        return True
    # Old has junk characters; new doesn't
    if q_old[1] < 0 and q_new[1] == 0:
        return True
    return False

# ── Main ─────────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true',
                        help='Show proposed changes without writing to DB/CSV')
    parser.add_argument('--dump',    action='store_true',
                        help='Print all extracted (title, numbers) pairs')
    args = parser.parse_args()

    print("Loading Sanskrit index pages (782–820)…")
    pages = load_index_pages()
    print(f"  {len(pages)} pages loaded")

    print("Extracting entries…")
    index = extract_sanskrit_index(pages)
    print(f"  {len(index)} unique Tohoku numbers found in index")

    if args.dump:
        # Group by title for display
        by_title = defaultdict(list)
        for no, title in sorted(index.items()):
            by_title[title].append(no)
        for title in sorted(by_title):
            nos = ', '.join(str(n) for n in sorted(by_title[title]))
            print(f"  {nos:<30}  {title}")
        return

    # ── Load current DB ──────────────────────────────────────────────────────────
    if not DB_TMP.exists():
        shutil.copy2(DB_PATH, DB_TMP)
    conn = sqlite3.connect(DB_TMP)
    cur  = conn.cursor()
    cur.execute("SELECT tohoku_no, sanskrit FROM entries ORDER BY tohoku_no")
    db_entries = {row[0]: row[1] for row in cur.fetchall()}
    conn.close()

    # ── Compute patches ──────────────────────────────────────────────────────────
    patches = {}   # tohoku_no -> new_title
    stats   = {'new': 0, 'improved': 0, 'unchanged': 0, 'not_in_db': 0}

    for no, idx_title in sorted(index.items()):
        if no not in db_entries:
            stats['not_in_db'] += 1
            continue
        old = db_entries[no]
        if not old:
            patches[no] = idx_title
            stats['new'] += 1
        elif is_better(idx_title, old):
            patches[no] = idx_title
            stats['improved'] += 1
        else:
            stats['unchanged'] += 1

    print(f"\nProposed patches:")
    print(f"  New (was empty):          {stats['new']:5d}")
    print(f"  Improved (better quality):{stats['improved']:5d}")
    print(f"  Unchanged (DB already OK):{stats['unchanged']:5d}")
    print(f"  Not in DB:                {stats['not_in_db']:5d}")

    if args.dry_run:
        print("\n--- Sample patches (first 30) ---")
        for no in sorted(patches)[:30]:
            old = db_entries.get(no, '')
            print(f"  {no:5d}  OLD: {old[:60]!r}")
            print(f"         NEW: {patches[no][:60]!r}")
        print("\n(dry-run — nothing written)")
        return

    if not patches:
        print("Nothing to patch.")
        return

    # ── Apply patches to DB ──────────────────────────────────────────────────────
    DB_TMP.unlink(missing_ok=True)
    shutil.copy2(DB_PATH, DB_TMP)
    conn = sqlite3.connect(DB_TMP)
    cur  = conn.cursor()
    cur.executemany(
        "UPDATE entries SET sanskrit = ? WHERE tohoku_no = ?",
        [(title, no) for no, title in patches.items()]
    )
    conn.commit()
    conn.close()
    shutil.copy2(DB_TMP, DB_PATH)
    print(f"\nSQLite updated: {DB_PATH}")

    # ── Rebuild CSV ──────────────────────────────────────────────────────────────
    conn = sqlite3.connect(DB_TMP)
    cur  = conn.cursor()
    # Detect schema
    cur.execute("PRAGMA table_info(entries)")
    cols = [row[1] for row in cur.fetchall()]
    data_cols = [c for c in cols if c != 'raw_block']
    cur.execute(f"SELECT {','.join(data_cols)} FROM entries ORDER BY tohoku_no")
    rows = cur.fetchall()
    conn.close()

    with open(CSV_PATH, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(data_cols)
        w.writerows(rows)
    print(f"CSV updated:    {CSV_PATH}")

    # ── Sample check ─────────────────────────────────────────────────────────────
    conn = sqlite3.connect(DB_TMP)
    cur  = conn.cursor()
    print("\nSample — entries improved by index (first 15 patches):")
    for no in sorted(patches)[:15]:
        cur.execute("SELECT sanskrit FROM entries WHERE tohoku_no = ?", (no,))
        row = cur.fetchone()
        print(f"  {no:5d}  {(row[0] or '')[:70]}")
    conn.close()
    print(f"\nTotal patches applied: {len(patches)}")

if __name__ == '__main__':
    main()
