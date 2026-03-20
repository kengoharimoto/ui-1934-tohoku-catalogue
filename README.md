# Ui et al. 1934 Tohoku Catalogue — Searchable Database

A machine-readable database of the **Complete Catalogue of the Tibetan Buddhist Canons (Bkaḥ-ḥgyur and Bstan-ḥgyur)** compiled by H. Ui, M. Suzuki, Y. Kanakura, and T. Tada (Sendai, 1934).

The Tohoku numbers in this catalogue are the standard reference numbers for texts in the **Derge edition** of the Tibetan Tripiṭaka.

---

## Contents

| File | Description |
|------|-------------|
| `tohoku_catalogue.db` | SQLite database — 3,993 entries |
| `tohoku_catalogue.csv` | Same data as CSV |
| `tohoku_ocr_pages/` | Raw OCR text, one file per page (851 pages) |
| `scripts/search.py` | Command-line search tool |
| `scripts/parse_and_build_db.py` | Parser — rebuild DB from OCR text |
| `scripts/ocr_fast.py` | OCR runner — re-run if OCR pages are missing |

The original PDF (`Ui et al 1934 Tohoku Catalogue.pdf`, 820 MB) is **not** included due to file size. Place it in this folder to regenerate OCR pages.

---

## Database Fields

| Column | Description |
|--------|-------------|
| `tohoku_no` | Tohoku / Derge catalogue number (1–4569) |
| `section` | Catalogue section (BKAH-HGYUR, MDO-SDE, RGYUD, etc.) |
| `folio` | Derge edition volume and folio (e.g. `Ba. 10b'—22b'`) |
| `sanskrit` | Sanskrit title (Roman script, OCR quality varies) |
| `translators` | Translator names |
| `revisers` | Reviser names |
| `cross_refs` | Cross-references to Nanjio, Kangyur (K.), and other catalogues |
| `raw_block` | Full OCR text block for that entry (useful for fallback search) |

**Coverage:** ~87% of entries extracted; ~30% have parsed Sanskrit titles. Many more have Sanskrit text in `raw_block` that can be found via full-text search.

---

## Usage

### Command-line search

```bash
# Look up by Tohoku number
python3 scripts/search.py 176

# Search Sanskrit title
python3 scripts/search.py "Vimalakirtinirdesa"

# Search by translator
python3 scripts/search.py "Jinamitra"

# Filter by section
python3 scripts/search.py --section RGYUD --limit 50

# Show full OCR block for an entry
python3 scripts/search.py 417 --full
```

### Python / SQLite

```python
import sqlite3
conn = sqlite3.connect("tohoku_catalogue.db")
cur = conn.cursor()

# Find Derge number from Sanskrit title
cur.execute("""
    SELECT tohoku_no, section, folio, sanskrit
    FROM entries
    WHERE sanskrit LIKE '%Vimalakirti%'
""")
print(cur.fetchall())

# Look up by number
cur.execute("SELECT * FROM entries WHERE tohoku_no = 176")
print(cur.fetchone())
```

---

## How It Was Built

The original catalogue is a scanned PDF with no embedded text. The database was built by:

1. **Extracting** page images with `pdfimages` (native 300 DPI JPEG, ~8 seconds)
2. **OCR** with Tesseract 4 (parallel, ~30 min for all 851 pages)
3. **Parsing** the OCR output — accounting for the two-column layout, hyphenated Sanskrit titles, and OCR artefacts

All OCR page texts are stored in `tohoku_ocr_pages/` so the database can be rebuilt or improved without re-running OCR.

### Rebuilding the database

```bash
python3 scripts/parse_and_build_db.py
```

### Re-running OCR (if OCR pages are missing)

Place the original PDF in this folder, then:

```bash
python3 scripts/ocr_fast.py
```

---

## Known Limitations

- **Two-column layout**: The OCR interleaves both columns line by line. Sanskrit titles are assigned to entries using a column-aware heuristic, but occasional off-by-one errors within a page are possible.
- **OCR errors in diacritics**: Sanskrit diacritics (ā, ī, ṃ, ñ, ṭ, etc.) are often garbled. Searching for simplified forms (e.g. `Prajna` instead of `Prajñā`) is recommended.
- **Tibetan script and Japanese/Chinese**: These are garbled in OCR and not parsed as structured fields.
- **Coverage**: ~575 entries are missing, mainly due to OCR errors in entry-number detection or cross-reference misidentification.

---

## Citation

Ui, H., Suzuki, M., Kanakura, Y., & Tada, T. (1934). *A Complete Catalogue of the Tibetan Buddhist Canons (Bkaḥ-ḥgyur and Bstan-ḥgyur)*. Sendai: Tōhoku Imperial University.

This database was generated programmatically from the scanned PDF using OCR and is provided as a research tool. Errors should be verified against the original catalogue.

---

## License

The database and scripts are released under [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/) (public domain dedication). The underlying catalogue is in the public domain (published 1934).
