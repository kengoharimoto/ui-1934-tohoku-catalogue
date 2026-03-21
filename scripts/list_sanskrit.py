#!/usr/bin/env python3
"""
List all Tohoku entries that have a Sanskrit title.

Usage:
  python3 scripts/list_sanskrit.py
  python3 scripts/list_sanskrit.py | grep -i "vajra"
  python3 scripts/list_sanskrit.py > sanskrit_titles.txt
"""

import shutil
import sqlite3
from pathlib import Path

CATALOG_DIR = Path(__file__).parent.parent
DB_TMP = Path("/tmp/tohoku_catalogue.db")
DB_PATH = CATALOG_DIR / "tohoku_catalogue.db"

if not DB_TMP.exists():
    shutil.copy2(DB_PATH, DB_TMP)

conn = sqlite3.connect(DB_TMP)
cur = conn.cursor()
cur.execute("""
    SELECT tohoku_no, section, raw_block
    FROM entries
    WHERE raw_block != ''
    ORDER BY tohoku_no
""")
rows = cur.fetchall()
conn.close()

print(f"{'No.':>6}  {'Section':<16}  Sanskrit title")
print("-" * 80)
for no, section, sanskrit in rows:
    print(f"{no:>6}  {(section or ''):16}  {sanskrit}")

print("-" * 80)
print(f"{len(rows)} entries with Sanskrit titles")
