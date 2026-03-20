#!/usr/bin/env python3
"""
Resumable parallel OCR for the Tohoku Catalogue.

Usage: python3 ocr_fast.py

- Extracts page images from the PDF using pdfimages (fast, ~8s for all 851 pages)
- Runs Tesseract OCR in parallel (6 workers by default)
- Saves one .txt file per page into OCR_OUT_DIR
- Automatically skips pages already done — safe to interrupt and re-run

Output: tohoku_ocr_pages/page_NNNN.txt  (in same folder as this script's parent)
"""

import os, glob, time, subprocess, tempfile, shutil
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

# --- Paths (relative to this script's location = "scripts/" subfolder) ---
SCRIPT_DIR  = Path(__file__).parent
CATALOG_DIR = SCRIPT_DIR.parent
PDF_PATH    = CATALOG_DIR / "Ui et al 1934 Tohoku Catalogue.pdf"
OCR_OUT_DIR = CATALOG_DIR / "tohoku_ocr_pages"
WORKERS     = 6

OCR_OUT_DIR.mkdir(exist_ok=True)

# ── Step 1: extract images ────────────────────────────────────────────────────
print("Extracting page images from PDF (this takes ~8s)...")
IMG_TMP = Path(tempfile.mkdtemp(prefix="tohoku_imgs_"))
t0 = time.time()
subprocess.run(
    ["pdfimages", "-j", str(PDF_PATH), str(IMG_TMP / "pg")],
    check=True, capture_output=True
)
print(f"  Done in {time.time()-t0:.1f}s")

images = sorted(IMG_TMP.glob("pg-*.jpg"))
print(f"  Found {len(images)} page images")

# ── Step 2: OCR ───────────────────────────────────────────────────────────────
def page_no(img_path: Path) -> int:
    """pg-000.jpg → page 1 (1-indexed)"""
    return int(img_path.stem[3:]) + 1

def ocr_one(img_path: Path):
    pno   = page_no(img_path)
    out   = OCR_OUT_DIR / f"page_{pno:04d}"
    if out.with_suffix(".txt").exists():
        return pno, 0, True   # already done
    result = subprocess.run(
        ["tesseract", str(img_path), str(out), "-l", "eng", "--psm", "6"],
        capture_output=True, text=True
    )
    return pno, result.returncode, False

todo  = [img for img in images
         if not (OCR_OUT_DIR / f"page_{page_no(img):04d}.txt").exists()]
skipped = len(images) - len(todo)
print(f"  {skipped} pages already done, {len(todo)} remaining")

if todo:
    done_count = 0
    errors     = []
    t1 = time.time()

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futures = {ex.submit(ocr_one, img): img for img in todo}
        for f in as_completed(futures):
            pno, rc, was_skip = f.result()
            if not was_skip:
                done_count += 1
                if rc != 0:
                    errors.append(pno)
                if done_count % 50 == 0 or done_count == len(todo):
                    elapsed = time.time() - t1
                    rate    = done_count / elapsed if elapsed > 0 else 1
                    eta     = (len(todo) - done_count) / rate
                    pct     = 100 * done_count / len(todo)
                    print(f"  [{pct:5.1f}%] {done_count}/{len(todo)} "
                          f"| {rate:.1f} pages/s | ETA {eta:.0f}s", flush=True)

    print(f"\nOCR complete in {(time.time()-t1)/60:.1f} min")
    if errors:
        print(f"Errors on pages: {errors}")
else:
    print("All pages already OCR'd!")

# Clean up temp images
shutil.rmtree(IMG_TMP)
print(f"Output: {OCR_OUT_DIR}")
total_done = len(list(OCR_OUT_DIR.glob("page_*.txt")))
print(f"Total pages with OCR text: {total_done}")
