"""Prepare the PUBLIC web-page repository (code only):  python make_public.py   ->  dist/commission-tracker-web/ and dist/commission-tracker-web.zip
Only the files listed in PUBLIC are copied. tests/ is never copied: test_core.py holds real customer names and amounts."""
import re, shutil, subprocess, sys
from pathlib import Path

from build_web import FILES                         # importing it also rebuilds index.html

ROOT = Path(__file__).parent
OUT = ROOT / "dist" / "commission-tracker-web"
PUBLIC = ["index.html", ".nojekyll", *FILES]
BAD = {"Box shared link": r"box\.com/s/[A-Za-z0-9]{20,}", "e-mail address": r"[\w.+-]+@[\w-]+\.(com|net|org)\b", "job number with prefix": r"\b(AGC|PGC|GC)2\d{5}\b"}
README = """# Commission Tracker (web page)

Runs in the browser (stlite: Streamlit + Python in WebAssembly). There is no server, and this repository holds no data and no secrets.
Data is read from Box with each person's own Box account; the Box Client Secret is typed into the page and stays in that browser.

Published with GitHub Pages: Settings -> Pages -> branch `main`, folder `/ (root)`.
"""

shutil.rmtree(OUT, ignore_errors=True)
for f in PUBLIC:
    text = (ROOT / f).read_text(encoding="utf-8")
    for what, rx in BAD.items():
        if m := re.search(rx, text):
            sys.exit(f"STOP: {f} contains a {what}: {m.group(0)}")
    (OUT / f).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / f, OUT / f)
(OUT / "README.md").write_text(README, encoding="utf-8")
shutil.make_archive(str(OUT), "zip", OUT)
print("ready:", OUT)
