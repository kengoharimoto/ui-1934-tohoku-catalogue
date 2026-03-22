# Ui et al. 1934 Tohoku Catalogue — Searchable Database

A machine-readable database of the **Complete Catalogue of the Tibetan Buddhist Canons (Bkaḥ-ḥgyur and Bstan-ḥgyur)** compiled by H. Ui, M. Suzuki, Y. Kanakura, and T. Tada (Sendai, 1934).

The Tohoku numbers in this catalogue are the standard reference numbers for texts in the **Derge edition** of the Tibetan Tripiṭaka.

---

## Contents

| File | Description |
|------|-------------|
| `tohoku_catalogue.db` | SQLite database — 4,113 entries |
| `tohoku_catalogue.csv` | Same data as CSV |
| `tohoku_ocr_pages/` | Raw OCR text, one file per page (851 pages) |
| `scripts/search.py` | Command-line search tool |
| `scripts/list_sanskrit.py` | Print all entries with Sanskrit titles |
| `scripts/list_field.py` | Print all non-empty entries for any field |
| `scripts/parse_and_build_db.py` | Parser — rebuild DB from Vision OCR JSON |
| `scripts/index_extract.py` | Patch Sanskrit titles from catalog index (pages 782–820) |

The original PDF (`Ui et al 1934 Tohoku Catalogue.pdf`, 820 MB) is **not** included due to file size. The database was built from a 220 MB compressed version of the PDF processed with the Google Cloud Vision API.

---

## Database Fields

| Column | Description |
|--------|-------------|
| `tohoku_no` | Tohoku / Derge catalogue number (1–4569) |
| `section` | Catalogue section (BKAH-HGYUR, MDO-SDE, RGYUD, etc.) |
| `folio` | Derge edition volume and folio (e.g. `Ma.175a'—239b`) |
| `tibetan` | ① Tibetan script title |
| `tibetan_wyl` | ② Wylie/Roman transliteration of the Tibetan title |
| `japanese` | ③ Japanese/Chinese title |
| `sanskrit` | ④ Sanskrit title (IAST, OCR quality varies) |
| `cross_refs` | ⑤ Cross-references to Taisho Tripiṭaka, Nanjio, Kangyur (K.), etc. |
| `translators` | ⑦ Tibetan translator names |
| `revisers` | ⑧ Reviser names |
| `raw_block` | Full OCR text for that entry (useful for fallback search) |

**Coverage:**

| Field | Entries | % |
|-------|---------|---|
| ① Tibetan script | 3,985 | 96% |
| ③ Japanese/Chinese | 2,342 | 56% |
| ⑤ Cross-references | 2,177 | 52% |
| ④ Sanskrit | 2,609 | 63% |
| ⑦ Translators | 1,567 | 38% |
| Folio | 3,260 | 79% |

---

## Usage

### Command-line search

```bash
# Look up by Tohoku number
python3 scripts/search.py 176

# Search Sanskrit title (partial match)
python3 scripts/search.py "Vimalakirt"

# Search Japanese/Chinese title
python3 scripts/search.py "般若"

# Search Tibetan Wylie transliteration
python3 scripts/search.py "dri-ma-med"

# Filter by section
python3 scripts/search.py "Vajra" --section RGYUD --limit 50

# Show full OCR block for an entry
python3 scripts/search.py 176 --full

# List all entries with Sanskrit titles
python3 scripts/list_sanskrit.py
python3 scripts/list_sanskrit.py > sanskrit_titles.txt

# List all non-empty entries for any field
python3 scripts/list_field.py --fields              # show available fields
python3 scripts/list_field.py japanese
python3 scripts/list_field.py translators --section RGYUD
python3 scripts/list_field.py sanskrit --sort field > sanskrit_sorted.txt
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

# Look up by Tohoku number
cur.execute("SELECT tohoku_no, tibetan, sanskrit, folio FROM entries WHERE tohoku_no = 176")
print(cur.fetchone())

# All entries with a Japanese/Chinese title in a given section
cur.execute("""
    SELECT tohoku_no, japanese, sanskrit
    FROM entries
    WHERE section = 'MDO-SDE' AND japanese != ''
""")
```

---

## How It Was Built

The original catalogue is a scanned PDF with no embedded text. The database was built in two stages:

**1. OCR — Google Cloud Vision API**

A 220 MB compressed grayscale version of the PDF was processed with the Vision API's `document_text_detection` mode, which returns structured bounding-box data for every text block on each page. This produces much higher quality results than Tesseract, particularly for mixed-script pages containing Tibetan, Japanese/Chinese, and IAST-diacriticised Sanskrit.

The output is stored as 43 JSON batch files in `Ui_1934_200dpi_gray_q40_OCR/` (not included in the repo due to size).

**2. Parsing — field-marker aware extraction**

The catalogue uses circled digits (①②③④⑤⑦⑧) as field markers for each entry. The parser (`scripts/parse_and_build_db.py`):

- Uses the Vision API bounding-box x-coordinates to split the two-column layout (threshold x = 0.48)
- Detects field-marker blocks — either Unicode circled digits embedded in content, or plain ASCII digits in very narrow standalone blocks — and routes subsequent content to the correct field
- Falls back to content-type heuristics (Tibetan Unicode range, CJK character count, IAST prefix matching) for entries where markers are absent or ambiguous in the OCR

### Rebuilding the database

Requires the Vision OCR JSON files in `Ui_1934_200dpi_gray_q40_OCR/`:

```bash
python3 scripts/parse_and_build_db.py
```

---

## Data Quality

The data quality is uneven and should be treated as a finding aid rather than a definitive source. The original catalogue is a dense, typographically complex document mixing four scripts on every page — Tibetan, Japanese/Chinese, IAST-diacriticised Sanskrit, and Wylie romanisation — and no OCR pipeline handles that combination reliably. Specific issues:

- **Sanskrit diacritics**: IAST characters (ā, ī, ū, ṃ, ñ, ṭ, ḍ, ś, ṣ, etc.) are frequently garbled, substituted with visually similar characters, or dropped entirely. The Sanskrit index (pages 782–820) was used as a second source to improve 1,293 entries, but roughly 37% of entries still lack a usable Sanskrit title. Searching without diacritics (e.g. `Prajna` instead of `Prajñā`) is recommended.
- **Tibetan script**: The Tibetan-script titles (field ①) are taken directly from the OCR. Individual characters are sometimes misread, particularly in ligatures and stacked consonants.
- **Japanese/Chinese**: Chinese character recognition is generally reliable for common characters, but rare or archaic forms used in 1930s Japanese Buddhist scholarship are often garbled. OCR-inserted spaces between characters have been removed in post-processing, but other artefacts remain.
- **Wylie transliteration**: The romanised Tibetan (field ②) is relatively clean, but long titles are often truncated where the OCR failed to capture the full block.
- **Field assignment**: The field-marker parser routes content to the correct field in the majority of cases, but misassignments occur — particularly for entries where the Vision API split a single text line into multiple blocks across the column boundary.
- **Coverage**: ~456 entries (roughly 10%) are missing from the database, mainly due to OCR errors in entry-number detection.

For any scholarly use, data should be verified against the original printed catalogue.

---

## Citation

Ui, H., Suzuki, M., Kanakura, Y., & Tada, T. (1934). *A Complete Catalogue of the Tibetan Buddhist Canons (Bkaḥ-ḥgyur and Bstan-ḥgyur)*. Sendai: Tōhoku Imperial University.

This database was generated programmatically from the scanned PDF using the Google Cloud Vision API and is provided as a research tool. Errors should be verified against the original catalogue.

---

## License

The database and scripts are released under [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/) (public domain dedication). The underlying catalogue is in the public domain (published 1934).
