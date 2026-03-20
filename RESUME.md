# Tohoku Catalogue Database Project — Resume Guide

## Project Goal
Convert the 820 MB scanned PDF "Ui et al 1934 Tohoku Catalogue.pdf" into a
searchable SQLite database + CSV, mapping Sanskrit titles ↔ Derge/Tohoku numbers.

---

## Current Status (as of 2026-03-20)

| Item | Status |
|------|--------|
| OCR (Tesseract 4) | **DONE** — 851 pages in `tohoku_ocr_pages/` |
| Database build | **DONE** — 3,993 entries, 1,208 with Sanskrit, 1,979 with folios |
| CSV export | **DONE** — `tohoku_catalogue.csv` (184 KB, 4,000 rows incl. header) |
| Git repo | **DONE** — commit `377bee8`, remote set to `github.com/kengoharimoto/ui-1934-tohoku-catalogue` |
| GitHub push | **PENDING** — VM has no outbound HTTPS; push manually from Mac Terminal |

**The `.git/` directory is already inside this folder.** To push:
```bash
cd "<path to this tohoku catalog folder>"
git push -u origin main
```
Use username `kengoharimoto` and your Personal Access Token as the password.

---

## Next Planned Improvement: Google Vision OCR

Tesseract OCR has limitations on this scanned catalog (especially for the
catalogue's small Roman type). Google Vision API produces significantly better
results and will increase the number of entries with correctly parsed Sanskrit
titles.

### Plan for Google Vision re-OCR session

1. **Extract page images** (fast, ~8 s):
   ```bash
   mkdir -p /tmp/tohoku_imgs
   pdfimages -j "/PATH/TO/tohoku catalog/Ui et al 1934 Tohoku Catalogue.pdf" /tmp/tohoku_imgs/pg
   ```
   This produces ~851 JPEG files named `pg-000.jpg`, `pg-001.jpg`, etc.

2. **Run Google Vision OCR** via the Vision API `document_text_detection` feature
   (handles multi-column layouts better than `text_detection`):
   ```python
   from google.cloud import vision
   client = vision.ImageAnnotatorClient()
   with open(image_path, 'rb') as f:
       response = client.document_text_detection(image=vision.Image(content=f.read()))
   text = response.full_text_annotation.text
   ```
   Save each page's text to `tohoku_ocr_pages/page_NNNN.txt`, overwriting the
   Tesseract versions. The parser (`parse_and_build_db.py`) reads from those same
   files, so no other changes are needed.

3. **Rebuild the database**:
   ```bash
   python3 scripts/parse_and_build_db.py
   ```

4. **Commit and push the improved version**:
   ```bash
   git add tohoku_ocr_pages/ tohoku_catalogue.db tohoku_catalogue.csv
   git commit -m "Re-OCR with Google Vision API — improved Sanskrit coverage"
   git push
   ```

### Key OCR quality issues to watch for with Vision output
- Entry numbers (e.g. `176.`) must be detected as such (not swallowed into text)
- Two-column layout: the parser already handles interleaved columns via
  `entries_by_line` grouping in `parse_and_build_db.py`
- Hyphenated Sanskrit words split across lines are rejoined by `assemble_sanskrit()`
- Cross-references like `(K. No. 599; Nj. No. 457)` are stripped before matching

---

## Database Stats (Tesseract baseline)

```
Total entries:          3,993  (out of ~4,569 in catalog — ~87% extraction rate)
With Sanskrit titles:   1,208
With folio numbers:     1,979
With translators:       1,243
```

The ~575 missing entries are mainly due to OCR mis-reading entry numbers.
Google Vision should substantially improve this figure.

---

## File Layout

```
tohoku catalog/
├── Ui et al 1934 Tohoku Catalogue.pdf   ← original 820 MB PDF (gitignored)
├── .git/                                ← git repo, remote = github.com/kengoharimoto/ui-1934-tohoku-catalogue
├── tohoku_ocr_pages/                    ← OCR text, one file per page
│   ├── page_0001.txt
│   └── ... (851 files total)
├── scripts/
│   ├── ocr_fast.py                      ← Tesseract OCR runner (resumable, skips done pages)
│   ├── parse_and_build_db.py            ← parser + DB builder (two-column aware)
│   └── search.py                        ← command-line search tool
├── tohoku_catalogue.db                  ← SQLite database
├── tohoku_catalogue.csv                 ← CSV export
└── RESUME.md                            ← this file
```

---

## Search Usage (quick reference)

```bash
# Search by number
python3 scripts/search.py 176

# Search by Sanskrit title (partial match)
python3 scripts/search.py "Vimalakīrti"
python3 scripts/search.py "Prajnaparamita"

# Restrict to a section (Kangyur sections: mdo, rgyud, etc.)
python3 scripts/search.py "Vajra" --section rgyud

# Full record including raw OCR block
python3 scripts/search.py 176 --full
```

Database columns: `tohoku_no`, `section`, `folio`, `sanskrit`, `translators`,
`revisers`, `cross_refs`, `raw_block`

---

## Technical Notes

- **VM filesystem resets between sessions** — only this folder is persistent
- **SQLite must be built in `/tmp/`** (bindfs mount blocks SQLite writes);
  `parse_and_build_db.py` already handles this with `shutil.copy2()` at the end
- **Git push from VM is blocked** — VM has no outbound HTTPS to GitHub;
  push from your Mac Terminal instead (the `.git/` is in this folder)
- **Two-column OCR parsing**: the catalog's two-column layout means OCR lines
  interleave both columns. The parser groups entry headers by OCR line position
  and assigns Sanskrit fragments alternately. See `parse_and_build_db.py` for
  the `entries_by_line` / `assigned_count` logic.
