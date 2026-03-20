# Tohoku Catalogue Database Project — Resume Guide

## What This Is
Converting the 820 MB scanned PDF "Ui et al 1934 Tohoku Catalogue.pdf" into a
searchable SQLite database + CSV, mapping Sanskrit titles ↔ Derge/Tohoku numbers.

## Current Status
- OCR is the bottleneck: each page takes ~0.5s; 851 pages total
- Completed so far: see `tohoku_ocr_pages/` — count the .txt files
- The OCR script automatically skips already-done pages, so just re-run it

## Step-by-Step Resume Instructions

### Step 1 — Re-extract images from PDF (takes ~8 seconds, always run fresh)
```bash
mkdir -p /tmp/tohoku_imgs
pdfimages -j "/PATH/TO/tohoku catalog/Ui et al 1934 Tohoku Catalogue.pdf" /tmp/tohoku_imgs/pg
```

### Step 2 — Run OCR (skips already-done pages automatically)
```bash
python3 "/PATH/TO/tohoku catalog/scripts/ocr_fast.py"
```
The script saves .txt files to `tohoku_ocr_pages/` in the workspace folder.
Re-run as many times as needed; it resumes from where it stopped.

### Step 3 — Parse OCR text into database
```bash
python3 "/PATH/TO/tohoku catalog/scripts/parse_and_build_db.py"
```
This creates `tohoku_catalogue.db` (SQLite) and `tohoku_catalogue.csv`.

### Step 4 — Search
```bash
python3 "/PATH/TO/tohoku catalog/scripts/search.py" "Vimalakīrti"
python3 "/PATH/TO/tohoku catalog/scripts/search.py" "176"
```

## File Layout
```
tohoku catalog/
├── Ui et al 1934 Tohoku Catalogue.pdf   ← original 820MB PDF
├── tohoku_ocr_pages/                     ← OCR text, one file per page (PERSISTENT)
│   ├── page_0001.txt
│   ├── page_0002.txt
│   └── ...
├── scripts/
│   ├── ocr_fast.py                       ← OCR runner (resumable)
│   ├── parse_and_build_db.py             ← parser + DB builder
│   └── search.py                         ← command-line search tool
├── tohoku_catalogue.db                   ← SQLite database (output)
├── tohoku_catalogue.csv                  ← CSV export (output)
└── RESUME.md                             ← this file
```

## Notes
- VM filesystem resets between sessions; only `tohoku catalog/` folder is persistent
- Always re-run Step 1 (image extraction) at the start of a new session; it's fast
- The PDF is scanned (not text-searchable), so OCR is mandatory
- OCR quality: Roman text (Sanskrit, Tibetan transliteration) is very good;
  Tibetan script and Japanese/Chinese are garbled (we skip those fields)
