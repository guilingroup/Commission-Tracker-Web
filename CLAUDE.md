# Commission Tracker - context for Claude Code

Owner: Hoang (accounts payable, Guilin Cabinets). Writes Vietnamese -> reply in Vietnamese; keep the app UI and READMEs in English.
This repository is PRIVATE and must stay so: its history holds real company files and `tests/test_core.py` holds real names and amounts. The web page is published from a separate PUBLIC, code-only repo (planned name `Commission-Tracker-Web`), prepared with `python make_public.py` -> `dist/`. Never put real company data or secrets in either one. Real Excel files are NOT in the repo; tests that need them read the folder in env `CT_REAL_DATA` and are skipped otherwise.

## What it is
Streamlit app that tracks sales commission per salesperson from three Box files (Jobsites, ChangeOrders, Invoice Payments), keeps an append-only payment history, and exports Excel statements. Two ways to run the SAME code:
- Desktop: `launcher.py` / `build_exe.bat` -> Windows .exe, opens http://localhost:8501.
- Web page: `build_web.py` writes `index.html` (repo root), which runs the app in the browser with stlite (Streamlit + Pyodide) on GitHub Pages of the public repo (Settings -> Pages -> `main`, folder `/ (root)`). Address: https://guilingroup.github.io/Commission-Tracker-Web/ . No server.

## Rules that never change
- 50% prepay = Contract Price x rate (10%) x 50%.
- Final: tax 4%; Net = Final - Tax - CO; Total = Net x rate; Balance = Total - Paid Portion (the fee is not subtracted).
- Only APPROVED change orders made by someone other than the salesperson are deducted; CO adjustments pay only the difference.
- History is append-only (revert and move keep a trace). `payout_history.db` is the master history; do not change how it is stored.
- No fake data delivered as real. The app keeps no copies of uploaded files (only paths/payment history/settings).
- Job number = 6 digits (`core.job_no`); known caveat: same number under AGC/GC/PGC prefixes merges.

## Layout
- `app.py` UI (Overview, Review, CO adjustments, History with 3 tabs: Overview/Export/Import, Excluded jobs, All jobs, Settings dialog).
- `commission/core.py` rules, SQLite (commission.db + ATTACHed payout_history.db), settings, history sync, notes, manual overrides.
- `commission/exporter.py` Excel exports (cycle statement, sales report by quarter). `commission/finaltable.py` final-pay table logic.
- `commission/boxapi.py` Box over the internet (OAuth 2.0 user login, Box API). Standard library only; in the browser it uses synchronous XMLHttpRequest (`IN_BROWSER = sys.platform == "emscripten"`). Defaults for Client ID / redirect / the 4 Box folder links are at the top of this file.
- `web/index.template.html` -> `build_web.py` -> `index.html` (loads stlite 1.14.0 from jsdelivr, mounts the files listed in FILES). After changing any .py file served to the browser: run `python build_web.py` and commit the new `index.html` (it holds a cache-busting `?v=`).
- Tests: `python -m pytest -q` (`tests/fake_box.py` is a fake Box API server).

## Box integration (current design)
- Each person signs in with their own Box account (permissions are theirs). Client Secret is typed once into the page (localStorage) or app; never in code.
- Four Box folders are mirrored into a local cache (`box_cache/`): settings, data (read-only), hist (`commission_history_latest.json` + `backup/`), notes. `pull()` at session start (30 s TTL), `push()` after changes (desktop: background thread; browser: at the end of every run via `push_now`).
- A folder can be given as a shared link OR as a browser address `.../folder/<id>` (`folder_id_of`); shared links go through GET /2.0/shared_items with header `BoxApi: shared_link=...` (`resolve`, tries host variants).
- Settings are one JSON file in the Box settings folder; machine-specific keys (`LOCAL_KEYS`) stay local. Gate screens show nothing when not signed in.
- Box Developer Console needs: OAuth redirect URIs http://localhost:8501 and https://guilingroup.github.io/Commission-Tracker-Web/; CORS Domains https://guilingroup.github.io; scopes read+write all files and folders; app authorized by the Box admin.

## State / open problems (2026-12-21)
- Desktop (localhost) version signs in and reads Box fine.
- Web version: the old page (Pages of this repo, `/docs`, old code) is retired; Pages is off here since the repo went private. The new public repo still has to be created by hand (Codespace token gets 403 on settings), then Box redirect URI updated, then tested with real Box.
- Box defaults in the code are folder addresses (`.../folder/<id>`), never shared links: the shared links could be opened without signing in, and they were in a public repo. The history shared link also pointed at a file, not a folder. The user has to remove those shared links in Box. A desktop install that saved the old links must have the folder addresses pasted in Settings.
- stlite needs IndexedDB for persistence; `index.html` falls back to in-memory mode when the browser blocks it (private window / file://). Always open the page via the https address, never from disk.
- Not yet tested in a real browser with real Box: IDBFS persistence, push of history/notes from the browser, Safari.

## Working style
Make the change, run the tests, rebuild `index.html` if browser-served files changed (`python make_public.py` does it and refreshes the public package, which must then be uploaded to the public repo), commit, push, then tell the user in Vietnamese what changed and what to do next.
