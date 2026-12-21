"""Build the static web page (GitHub Pages) from the app:  python build_web.py   ->  index.html (repository root)
The page runs the same Streamlit app inside the browser (stlite / Pyodide). There is no server."""
import json, shutil, time
from pathlib import Path

ROOT = Path(__file__).parent
OUT = ROOT                                         # GitHub Pages serves the repository root: index.html next to app.py and commission/
STLITE = "1.14.0"
FILES = ["app.py", "commission/core.py", "commission/finaltable.py", "commission/exporter.py", "commission/boxapi.py"]

VER = str(int(time.time()))                                   # cache-busting: a changed build is never served from an old cached copy
manifest = {f: {"url": f"./{f}?v={VER}"} for f in FILES}
html = (ROOT / "web" / "index.template.html").read_text(encoding="utf-8")
html = html.replace("__STLITE__", STLITE).replace("__FILES__", json.dumps(manifest, indent=2))
(OUT / "index.html").write_text(html, encoding="utf-8")
(OUT / ".nojekyll").write_text("")
print("built", OUT, "-", len(FILES), "files")
