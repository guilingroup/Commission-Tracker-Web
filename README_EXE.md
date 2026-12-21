# Running as an .exe (no Python / pip needed on the company PC)

The .exe must be BUILT on Windows (not cross-built from Mac/Linux). Do this once on any machine with Python and internet
(a home PC, or ask IT). The company PC only receives the result.

## Option A: Windows PC with Python 3.10–3.12 and internet
1. Unzip the project and double-click `build_exe.bat` (5–10 minutes the first time).
2. Result: folder `C:\ct_build\dist\CommissionTracker\` (~450 MB; the script uses the short path `C:\ct_build`). Zip it and copy it to the company PC (USB/OneDrive).
3. Company PC: unzip, double-click `CommissionTracker.exe`. The browser opens http://localhost:8501.
   Keep the black console window open while using the app; closing it stops the app.

## Option B: no installs (GitHub Actions, needs a personal GitHub account)
1. Create a PRIVATE repo and push the project (DELETE `tests/real_data` first, it contains company data).
2. Actions tab → "build-windows-exe" → Run workflow. Download the artifact `CommissionTracker-windows`.

## Notes
- Error `No such file or directory ... .venv\Lib\site-packages\streamlit\...` = path longer than 260 characters (usually a deep OneDrive folder). Keep the project in a short path such as `C:\ct`.
- Data is stored outside the .exe folder: by default `C:\Users\<name>\CommissionData` (change it in the sidebar). To update the app, just replace the .exe folder; the data stays.
- Windows SmartScreen / antivirus may warn about an "unknown publisher" because the file is not signed. If the company blocks unknown .exe files, IT must allow this folder.
- Quick check of the packaged build: open cmd, `set CT_SELFTEST=1`, run `CommissionTracker.exe` → prints `SELFTEST OK`.
- If port 8501 is busy: `set CT_PORT=8502` before running.
- Moving data between computers: History tab → Export history (a .json file) → Import on the other computer.

## Notes on the window-less start
- The .exe now starts **without a black console window**. Double-click it and the browser opens by itself.
- Starting it again while it is already running just opens the browser on the running copy.
- To stop the program use the **power button (⏻)** at the top right of the page. Closing only the browser tab leaves it running in the background.
- Everything that used to be in the sidebar or the Upload tab is now in the **Settings window (gear ⚙ at the top right)**: data files, rules (tolerance, Final threshold) and data folder.
- If something goes wrong at start-up, look at `%TEMP%\CommissionTracker.log`. `CT_SELFTEST=1` writes its result to `%TEMP%\CommissionTracker_selftest.txt`.
