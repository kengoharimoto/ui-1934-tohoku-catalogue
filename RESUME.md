# Tohoku Catalogue Database Project — Resume Guide

## Project Goal
Convert the 820 MB scanned PDF "Ui et al 1934 Tohoku Catalogue.pdf" into a
searchable SQLite database + CSV, mapping Sanskrit titles ↔ Derge/Tohoku numbers.

---

## Current Status (as of 2026-03-21)

| Item | Status |
|------|--------|
| OCR — Google Vision API | **DONE** — 851 pages in `Ui_1934_200dpi_gray_q40_OCR/` |
| OCR text pages | **DONE** — extracted to `tohoku_ocr_pages/` |
| Database build | **DONE** — 4,113 entries; see stats below |
| Sanskrit index patch | **DONE** — `scripts/index_extract.py`; Sanskrit coverage 37% → 63% |
| CSV export | **DONE** — `tohoku_catalogue.csv` |
| Git repo | **DONE** — remote = `github.com/kengoharimoto/ui-1934-tohoku-catalogue` |
| GitHub push | **DONE** — published |

**The `.git/` directory is already inside this folder.** To push future changes:
```bash
cd "<path to this tohoku catalog folder>"
git push
```

---

## Database Stats (field-marker aware parser — current)

```
Total entries:           4,113  (out of ~4,569 in catalog — ~90% extraction rate)
① Tibetan script:        3,985  (96%)   ← NEW field vs previous build
② Tibetan (Wylie):       1,332  (32%)
③ Japanese/Chinese:      2,342  (56%)
④ Sanskrit titles:       2,609  (63%)   ← patched from catalog index (pages 782–820)
⑤ Cross-references:      2,177  (52%)   ← NEW field vs previous build
   Folio numbers:         3,260  (79%)
⑦ Translators:           1,567  (38%)
⑧ Revisers:                163   (4%)
```

Compared to earlier builds:
```
                   Tesseract    Vision v1    Vision v2    Vision v2 + index
Total entries:     3,993        4,113        4,113        4,113
① Tibetan script:    —            —          3,985        3,985
② Wylie:           1,208        1,210        1,332        1,332
③ Japanese:            —        1,909        2,342        2,342
④ Sanskrit:        1,208        1,267        1,538        2,609  (index patch)
⑤ Cross-refs:          —            —        2,177        2,177
   Folio:          1,979        3,260        3,260        3,260
⑦ Translators:       —         1,157        1,567        1,567
```

---

## Database Schema (current — 11 columns)

```sql
CREATE TABLE entries (
    tohoku_no    INTEGER PRIMARY KEY,   -- Derge / Tohoku number
    section      TEXT,                  -- e.g. MDO-SDE, RGYUD, BKAH-HGYUR
    folio        TEXT,                  -- e.g. "Ma.175a'—239b"
    tibetan      TEXT,                  -- ① Tibetan script title
    tibetan_wyl  TEXT,                  -- ② Wylie/Roman transliteration
    japanese     TEXT,                  -- ③ Japanese/Chinese title
    sanskrit     TEXT,                  -- ④ Sanskrit title (IAST)
    cross_refs   TEXT,                  -- ⑤ Cross-refs incl. Taisho numbers
    translators  TEXT,                  -- ⑦ Translator names
    revisers     TEXT,                  -- ⑧ Reviser names
    raw_block    TEXT                   -- full OCR text (fallback search)
);
```

---

## File Layout

```
tohoku catalog/
├── Ui et al 1934 Tohoku Catalogue.pdf      ← original 820 MB PDF (gitignored)
├── Ui_1934_200dpi_gray_q40.pdf             ← 220 MB compressed version
├── Ui_1934_200dpi_gray_q40_OCR/            ← Google Vision JSON output (43 files, gitignored)
│   ├── output-1-to-20.json
│   └── ...
├── .git/                                   ← git repo
├── tohoku_ocr_pages/                       ← OCR text, one file per page (851 files)
├── scripts/
│   ├── ocr_fast.py                         ← legacy Tesseract OCR runner
│   ├── parse_and_build_db.py               ← field-marker aware parser (Vision JSON)
│   ├── index_extract.py                    ← patch Sanskrit from catalog index pp.782-820
│   ├── list_sanskrit.py                    ← list all entries with Sanskrit titles
│   └── search.py                           ← command-line search tool
├── tohoku_catalogue.db                     ← SQLite database
├── tohoku_catalogue.csv                    ← CSV export (10 data columns)
└── RESUME.md                               ← this file
```

---

## Search Usage (quick reference)

```bash
# Search by Tohoku number
python3 scripts/search.py 176

# Search by Sanskrit title (partial match, IAST)
python3 scripts/search.py "Vimalakirt"
python3 scripts/search.py "Prajn"

# Search by Japanese/Chinese title
python3 scripts/search.py "維摩"
python3 scripts/search.py "般若"

# Search by Tibetan Wylie transliteration
python3 scripts/search.py "dri-ma-med"

# Restrict to a section
python3 scripts/search.py "Vajra" --section RGYUD

# Show full OCR block
python3 scripts/search.py 176 --full
```

Database columns: `tohoku_no`, `section`, `folio`, `tibetan`, `tibetan_wyl`,
`japanese`, `sanskrit`, `cross_refs`, `translators`, `revisers`, `raw_block`

---

## Technical Notes

- **VM filesystem resets between sessions** — only this folder is persistent
- **SQLite must be built in `/tmp/`** (bindfs mount blocks SQLite writes);
  `parse_and_build_db.py` already handles this with `shutil.copy2()` at the end
- **Git push from VM is blocked** — VM has no outbound HTTPS to GitHub;
  push from your Mac Terminal instead (the `.git/` is in this folder)
- **Field-marker extraction**: The parser uses the catalog's circled-digit markers
  (①②③④⑤⑦⑧) as primary field anchors. Vision OCR renders these as either:
  (a) actual Unicode circled digits in a content block, OR
  (b) plain ASCII digits in very narrow standalone blocks (x_width < 0.06)
  The parser detects both forms and routes subsequent content to the correct field.
  Heuristic fallback (content-type detection) fills any fields that markers missed.
- **Column split** — `COL_SPLIT = 0.48` (normalised x). Blocks with centre-x < 0.48
  → left column, ≥ 0.48 → right column.
- **Vision OCR spacing** — Word-by-word output inserts spaces between tokens:
  `[ Ka . 1b ' — 311a ]` instead of `[Ka.1b'—311a]`. Folio regex uses `\s*` between
  all tokens.
- **Folio format** — `Ka.1b'—311a` after normalisation.
- **Known limitations**: A small number of entries have field-marker misassignments
  when Vision OCR confuses similar-looking circled digits (e.g., ② vs ③). Post-
  processing sanity checks correct the most common cases (CJK in Wylie field,
  Sanskrit in Japanese field, translator in Sanskrit field).
- **Vision OCR JSON files** — located in `Ui_1934_200dpi_gray_q40_OCR/` (43 JSON
  files, ~20 pages each). The parser reads these directly.
