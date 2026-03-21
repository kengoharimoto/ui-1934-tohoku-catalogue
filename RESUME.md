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
| CSV export | **DONE** — `tohoku_catalogue.csv` |
| Git repo | **DONE** — remote = `github.com/kengoharimoto/ui-1934-tohoku-catalogue` |
| GitHub push | **DONE** — published |

**The `.git/` directory is already inside this folder.** To push future changes:
```bash
cd "<path to this tohoku catalog folder>"
git push
```

---

## Database Stats (Google Vision OCR — current)

```
Total entries:           4,113  (out of ~4,569 in catalog — ~90% extraction rate)
With Sanskrit titles:    1,267  (30%)
With Tibetan Wylie:      1,210  (29%)  ← new field vs Tesseract baseline
With Japanese/Chinese:   1,909  (46%)  ← new field vs Tesseract baseline
With folio numbers:      3,260  (79%)
With translators:        1,157  (28%)
```

Compared to the earlier Tesseract baseline:
```
                   Tesseract    Vision
Total entries:     3,993        4,113  (+120)
Sanskrit:          1,208        1,267  (+59)
Folio:             1,979        3,260  (+1,281)
Tibetan Wylie:       —          1,210  (new)
Japanese/Chinese:    —          1,909  (new)
```

The remaining ~450 unextracted entries are mostly due to OCR noise in entry-number
regions. The `raw_block` field provides full-text fallback search for these.

---

## File Layout

```
tohoku catalog/
├── Ui et al 1934 Tohoku Catalogue.pdf      ← original 820 MB PDF (gitignored)
├── Ui_1934_200dpi_gray_q40.pdf             ← 220 MB compressed version
├── Ui_1934_200dpi_gray_q40_OCR/            ← Google Vision JSON output (43 files)
│   ├── output-1-to-20.json
│   └── ...
├── .git/                                   ← git repo
├── tohoku_ocr_pages/                       ← OCR text, one file per page (851 files)
├── scripts/
│   ├── ocr_fast.py                         ← legacy Tesseract OCR runner
│   ├── parse_and_build_db.py               ← Vision-native parser (bounding-box aware)
│   └── search.py                           ← command-line search tool
├── tohoku_catalogue.db                     ← SQLite database
├── tohoku_catalogue.csv                    ← CSV export
└── RESUME.md                               ← this file
```

---

## Search Usage (quick reference)

```bash
# Search by Tohoku number
python3 scripts/search.py 176

# Search by Sanskrit title (partial match, IAST)
python3 scripts/search.py "Vimalakīrti"
python3 scripts/search.py "Prajnaparamita"

# Search by Japanese/Chinese title
python3 scripts/search.py "維摩"
python3 scripts/search.py "般若波羅蜜"

# Search by Tibetan Wylie transliteration
python3 scripts/search.py "dri-ma-med"

# Restrict to a section
python3 scripts/search.py "Vajra" --section RGYUD

# Show full OCR block
python3 scripts/search.py 176 --full
```

Database columns: `tohoku_no`, `section`, `folio`, `sanskrit`, `tibetan_wyl`,
`japanese`, `translators`, `revisers`, `cross_refs`, `raw_block`

---

## Technical Notes

- **VM filesystem resets between sessions** — only this folder is persistent
- **SQLite must be built in `/tmp/`** (bindfs mount blocks SQLite writes);
  `parse_and_build_db.py` already handles this with `shutil.copy2()` at the end
- **Git push from VM is blocked** — VM has no outbound HTTPS to GitHub;
  push from your Mac Terminal instead (the `.git/` is in this folder)
- **Vision OCR parser uses bounding boxes** — the column split threshold is
  `COL_SPLIT = 0.48` (normalised x). Blocks with centre-x < 0.48 → left column,
  ≥ 0.48 → right column. This is set in `parse_and_build_db.py`.
- **Vision OCR JSON files** — located in `Ui_1934_200dpi_gray_q40_OCR/` (43 JSON
  files, ~20 pages each). The parser reads these directly; `tohoku_ocr_pages/`
  contains the extracted plain-text versions (for the text-based search fallback).
- **Folio format** — Vision OCR adds spaces between tokens, e.g. `[ Ka . 1b ' — 311a ]`.
  The folio regex normalises these to `Ka.1b'—311a`.
- **Sanskrit spacing** — Vision OCR separates hyphen-joined words with spaces
  (e.g. `Arya - Vimalakirtinirdesa`). This is cosmetic; search works correctly.
