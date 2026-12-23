"""Local UI:  streamlit run app.py   (no sample data, only the files you upload)"""
import json
import os
import tempfile
import time
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from commission import boxapi
from commission import core as c
from commission.finaltable import FIN_MAP, apply_edits, cycle_reason, early_reason, pay_list_block

st.set_page_config(page_title="Commission Tracker", layout="wide", initial_sidebar_state="collapsed")

# ---------- data folder (remembered between runs)
boot = c.read_boot()
data_dir = boot.get("data_dir", os.environ.get("CT_DATA_DIR") or str(Path.home() / "CommissionData"))


USE_API = boot.get("box_mode") == "api" or not boot.get("box_settings_dir")      # Box over the internet (default); Box Drive folders only if set up before
CACHE = Path(data_dir) / "box_cache"
SETFILE = boot.get("settings_file") or c.DEFAULT_SETTINGS_FILE


def _api_form(key):
    """Client ID / secret / the four Box folder links / settings file name. Returns True when saved."""
    cr = boxapi.load()
    cid = st.text_input("Box app Client ID", value=cr["client_id"], key=f"{key}_cid")
    sec = st.text_input("Box app Client Secret", value="", type="password", key=f"{key}_sec",
                        placeholder="saved on this computer - leave empty to keep it" if cr.get("client_secret") else "paste the Client Secret (kept only on this computer)")
    red = st.text_input("Redirect URI (must be the same as in the Box app)", value=cr["redirect"], key=f"{key}_red")
    urls = {}
    for k, t_ in (("settings", "Settings folder (paste the folder address from the browser, or a shared link)"), ("data", "Data folder: Jobsites / ChangeOrders / Invoices (folder address or shared link)"),
                  ("hist", "History folder (folder address or shared link)"), ("notes", "Job notes folder (folder address or shared link)")):
        urls[k] = st.text_input(t_, value=cr["urls"][k], key=f"{key}_u_{k}")
    nn = st.text_input("Settings file name", value=SETFILE, key=f"{key}_name")
    if st.button("Save", key=f"{key}_save", type="primary"):
        boxapi.set_config(cid, sec, red, urls)
        nn = nn.strip() or c.DEFAULT_SETTINGS_FILE
        c.write_boot(box_mode="api", settings_file=nn if nn.lower().endswith(".json") else nn + ".json")
        st.session_state["_pulled_at"] = 0
        return True
    return False


def box_api_gate(problems=(), title="Sign in with Box"):
    """Not signed in / Box cannot be reached: ONLY this screen is shown, never data read earlier."""
    st.markdown("#### Commission Tracker")
    st.markdown(f"# {title}")
    st.warning("The program needs you to be signed in to Box (with your own Box account) before it shows anything. Nothing old is kept on screen.")
    for m in problems:
        st.error(m)
    cr = boxapi.load()
    if not cr.get("client_secret"):
        st.markdown("**Step 1 - Paste the Client Secret** of the Box app (Box Developer Console → your app → Configuration), then press Save.")
    else:
        st.markdown("**Step 1 - Sign in with Box.** A Box page opens; sign in with your company account and press Grant access. You come back here automatically.")
        g1, g2, _ = st.columns([1.6, 1.2, 4])
        g1.link_button("Sign in with Box", boxapi.authorize_url(), type="primary")
        if g2.button("Try again", key="gate_retry"):
            st.session_state["_pulled_at"] = 0
            st.rerun()
        _au = boxapi.authorize_url()
        st.markdown(f"If the button does nothing (a pop-up blocker may stop the new tab): [open the Box sign-in page here]({_au}) - or copy this address into the browser:")
        st.code(_au, language=None)
        st.caption(f"Box brings you back to {cr['redirect']} - that address must be listed as a Redirect URI in the Box app (Configuration → OAuth 2.0 Redirect URI → Save).")
    if cr.get("refresh_token") and st.button("Test Box connection", key="gate_test"):
        try:
            with st.spinner("Asking Box..."):
                st.code("\n".join(boxapi.diagnose()), language=None)
        except boxapi.BoxError as e:
            st.error(str(e))
    with st.expander("Box app and folder links", expanded=not cr.get("client_secret")):
        if _api_form("gate"):
            st.rerun()


def box_gate(problems, title="Sign in to Box", settings=None):
    if USE_API:
        return box_api_gate(problems, title)
    return _box_gate_drive(problems, title, settings)


def _box_gate_drive(problems, title="Sign in to Box", settings=None):
    """A Box folder / data file cannot be reached: show ONLY this screen (Box sign-in first), never data read earlier."""
    st.markdown("#### Commission Tracker")
    st.markdown(f"# {title}")
    st.warning("The program cannot reach the Box data right now, so nothing is shown (no old copy of the data is kept on screen).")
    for m in problems:
        st.caption(m)
    st.markdown("**Step 1 - Sign in to Box** (browser), and make sure **Box Drive** is running and signed in on this computer.")
    g1, g2, _ = st.columns([1.6, 1.2, 4])
    g1.link_button("Sign in to Box (open in browser)", c.SETTINGS_URL, type="primary")
    if g2.button("Try again", key="gate_retry"):
        st.rerun()
    st.markdown("**Step 2 - Tell the program which Box folders to use** (Box Drive folders on this computer, e.g. `C:\\Users\\you\\Box\\...`).")
    bd = c.read_boot()
    S_ = settings or {}
    if st.button("Find my Box folders automatically", key="g_find"):
        f = c.find_box_folders()
        for k, key in (("settings", "g_dir"), ("data", "g_box_data_dir"), ("hist", "g_box_hist_dir"), ("notes", "g_box_notes_dir")):
            if f.get(k):
                st.session_state[key] = f[k]
        st.session_state["g_found"] = f
    f = st.session_state.get("g_found")
    if f is not None:
        st.caption("Found: " + (", ".join(f"{k} = {v}" for k, v in f.items()) if f else "no Box Drive folder found - is Box Drive installed and signed in?"))
    nf = st.text_input("Settings folder", value=bd.get("box_settings_dir", ""), key="g_dir")
    nn = st.text_input("Settings file name", value=bd.get("settings_file", c.DEFAULT_SETTINGS_FILE), key="g_name")
    dirs = {}
    for k, t_ in (("box_data_dir", "Data folder (Jobsites / ChangeOrders / Invoices)"), ("box_hist_dir", "History sync folder"), ("box_notes_dir", "Job notes folder")):
        dirs[k] = st.text_input(t_, value=S_.get(k, ""), key=f"g_{k}")
    if st.button("Save and try again", key="g_save", type="primary"):
        c.write_boot(box_settings_dir=nf.strip().strip('"'), settings_file=nn.strip())
        if settings is not None:
            c.save_settings(data_dir, {**settings, **{k: v.strip().strip('"') for k, v in dirs.items()}})
        st.rerun()
    with st.expander("Stop using Box for settings"):
        st.caption("The program goes back to a local settings file on this computer (the Box file is not touched).")
        if st.button("Stop using Box for settings", key="g_off"):
            c.disable_box_settings(data_dir)
            st.rerun()


if USE_API:
    _oc = os.environ.get("CT_OAUTH_CODE") or st.query_params.get("code", "")          # Box sent the person back here after the sign-in
    if _oc and _oc != st.session_state.get("_oauth_used"):
        st.session_state["_oauth_used"] = _oc
        try:
            boxapi.exchange_code(_oc, os.environ.get("CT_OAUTH_STATE") or st.query_params.get("state", ""))
            c.write_boot(box_mode="api")
            st.session_state["_pulled_at"] = 0
        except boxapi.BoxError as e:
            st.session_state["box_err"] = str(e)
        if "code" in st.query_params:
            st.query_params.clear()
        st.rerun()
    _berr = st.session_state.pop("box_err", "")
    if not boxapi.signed_in():
        box_api_gate([_berr] if _berr else [])
        st.stop()
    if time.time() - st.session_state.get("_pulled_at", 0) > 30:
        try:
            with st.spinner("Reading Box..."):
                boxapi.pull(CACHE, SETFILE)
            st.session_state["_pulled_at"] = time.time()
        except boxapi.BoxAuthError as e:
            box_api_gate([str(e)])
            st.stop()
        except boxapi.BoxError as e:
            box_api_gate([str(e)], "Box cannot be reached")
            st.stop()
    _sf = CACHE / "settings" / SETFILE
    if not _sf.exists():                                            # first time: the settings file does not exist on Box yet -> create it (uploaded in the background)
        c._write_json(_sf, {k: v for k, v in c.SETTINGS_DEFAULT.items() if k not in c.LOCAL_KEYS})
    if boot.get("box_settings_dir") != str(CACHE / "settings") or boot.get("box_mode") != "api":
        boot = c.write_boot(box_mode="api", box_settings_dir=str(CACHE / "settings"), settings_file=SETFILE)
    boxapi.start_background(CACHE, SETFILE)

try:
    S = c.load_settings(data_dir)
    _bp = c.box_problems(S)
except c.BoxUnavailable as e:
    S, _bp = None, [str(e)]
if USE_API and S is not None:
    S["box_data_dir"], S["box_hist_dir"], S["box_notes_dir"] = (str(CACHE / n_) for n_ in ("data", "hist", "notes"))
    _fs0 = c.folder_sources(S["box_data_dir"])
    _bp = [f"{t_} was not found in the Box data folder." for k_, t_ in (("js", "Jobsites.xlsx"), ("co", "ChangeOrders.xlsx")) if k_ not in _fs0]
if _bp:
    box_gate(_bp, settings=S)
    st.stop()
conn = c.connect(data_dir)
S["paths"] = {}                                           # Box only: single local file paths are no longer used


def persist(**changes):
    """Save to settings.json when something changed."""
    if any(S.get(k) != v for k, v in changes.items()):
        S.update(changes)
        c.save_settings(data_dir, S)
        if USE_API and boxapi.IN_BROWSER:
            boxapi.push_now(CACHE, SETFILE)


for m in st.session_state.pop("flash", []):
    st.toast(m)

# ---------- data comes from the file PATHS saved in settings (re-read only when the path or the file changed)
if not (S.get("box_data_dir") or "").strip():
    box_gate(["No Box data folder chosen yet."], title="Choose your Box folders", settings=S)
    st.stop()
_sync = c.sync_sources(conn, {**S, "paths": {}})
_missing = [m for m in _sync["errors"].values() if "not found" in m]
if _missing:                                                      # a configured file / folder is gone: no cached numbers on screen
    box_gate(_missing, title="A data file cannot be reached", settings=S)
    st.stop()
if _sync["sigs"] != S.get("sigs"):
    persist(sigs=_sync["sigs"])
for _k, _v in _sync["loaded"].items():
    st.toast(f"Loaded {c.SOURCES[_k][0]}: {_v.get('rows', _v.get('jobs', ''))} rows")

# ---------- payout history <-> shared (Box Drive) folder: automatic, the history on this computer stays the master
def _hist_sync():
    r = c.sync_history(conn, S)
    if r["state"] != (S.get("hist_sync") or {}):
        persist(hist_sync=r["state"])
    st.session_state["hist_status"] = r
    return r


_hs = _hist_sync()
if _hs["action"] in ("pull", "merge"):
    st.toast(_hs["msg"])

NOTES = c.load_notes(data_dir, S)                                  # one note per job, read fresh at every run (shared via Box when configured)
note_of = lambda jn: (NOTES.get(jn) or {}).get("note", "")

# ---------- cycle list
now = datetime.now()
months = [(now.year + (now.month + k - 1) // 12, (now.month + k - 1) % 12 + 1) for k in range(-18, 2)]
CYCLES = sorted((f"{y}-{m:02d}-{h}" for y, m in months for h in "AB"), reverse=True)
label = lambda x: c.cycle_label(x)


# ---------- Settings window (opens from the gear icon) + quit
def _browse(key):
    """Native 'open file' dialog. Windows: PowerShell + WinForms (always there, no extra packages); elsewhere: tkinter. On failure, say so."""
    import subprocess, sys
    p, err = "", ""
    try:
        if sys.platform.startswith("win"):
            ps = ("Add-Type -AssemblyName System.Windows.Forms; $o=New-Object System.Windows.Forms.Form; $o.TopMost=$true; "
                  "$f=New-Object System.Windows.Forms.OpenFileDialog; $f.Title='Choose an Excel file'; "
                  "$f.Filter='Excel files (*.xlsx;*.xlsm)|*.xlsx;*.xlsm|All files (*.*)|*.*'; "
                  "if($f.ShowDialog($o) -eq [System.Windows.Forms.DialogResult]::OK){ [Console]::Out.Write($f.FileName) }")
            r = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                               timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            p = (r.stdout or "").strip()
            if r.returncode != 0 and not p:
                err = (r.stderr or "").strip()[:150]
        else:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk(); root.withdraw(); root.attributes("-topmost", True)
            p = filedialog.askopenfilename(title="Choose an Excel file", filetypes=[("Excel", "*.xlsx *.xlsm"), ("All files", "*.*")])
            root.destroy()
    except Exception as e:
        err = str(e)[:150]
    if p:
        st.session_state[f"p_{key}"] = p
    elif err:
        st.session_state["flash"] = [f"Could not open the file dialog ({err}). Paste the file path into the box instead."]




def _browse_dir(key):
    """Native 'choose folder' dialog (Windows: PowerShell FolderBrowserDialog; elsewhere tkinter)."""
    import subprocess, sys
    p, err = "", ""
    try:
        if sys.platform.startswith("win"):
            ps = ("Add-Type -AssemblyName System.Windows.Forms; $f=New-Object System.Windows.Forms.FolderBrowserDialog; "
                  "$f.Description='Choose the folder (Box Drive)'; $o=New-Object System.Windows.Forms.Form; $o.TopMost=$true; "
                  "if($f.ShowDialog($o) -eq [System.Windows.Forms.DialogResult]::OK){ [Console]::Out.Write($f.SelectedPath) }")
            r = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                               timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            p = (r.stdout or "").strip()
            if r.returncode != 0 and not p:
                err = (r.stderr or "").strip()[:150]
        else:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk(); root.withdraw(); root.attributes("-topmost", True)
            p = filedialog.askdirectory(title="Choose the folder")
            root.destroy()
    except Exception as e:
        err = str(e)[:150]
    if p:
        st.session_state[f"p_{key}"] = p
    elif err:
        st.session_state["flash"] = [f"Could not open the folder dialog ({err}). Paste the folder path into the box instead."]


def _find_box():
    f = c.find_box_folders()
    if f.get("data"):
        st.session_state["p_box_data"] = f["data"]
    if f.get("hist"):
        st.session_state["p_box_hist"] = f["hist"]
    st.session_state["box_found"] = f


def _load(key, clear=False):
    """Save the path, read the file now, remember a message for the window."""
    paths = {**(S.get("paths") or {}), key: st.session_state[f"p_{key}"].strip().strip('"')}
    persist(paths=paths)
    if clear:
        persist(sigs={k: v for k, v in (S.get("sigs") or {}).items() if k != key})
    res = c.sync_sources(conn, S)
    persist(sigs=res["sigs"])
    st.session_state["sync_err"] = res["errors"]
    for k, v in res["loaded"].items():
        st.session_state.setdefault("dlg_msgs", []).append(f"Loaded {c.SOURCES[k][0]}: {v.get('rows', v.get('jobs', ''))} rows")


def _box_api_section():
    st.markdown("##### Box (online)")
    st.caption("You are signed in to Box with your own account; Box permissions are yours. The app reads the four Box folders over the internet "
               "and sends every change back to Box within seconds. The Client Secret and sign-in stay only on this computer.")
    b1, b2, b3 = st.columns([1.3, 1.5, 4], vertical_alignment="center")
    if b1.button("Sync now", key="api_sync", type="primary"):
        st.session_state["_pulled_at"] = 0
        try:
            boxapi.flush(CACHE, SETFILE)
        except boxapi.BoxError as e:
            st.session_state.setdefault("dlg_msgs", []).append(f"Upload problem: {e}")
        st.rerun()
    if b2.button("Sign out of Box", key="api_out"):
        boxapi.sign_out()
        st.rerun()
    if boxapi.BG.error:
        st.error(f"Changes could not be sent to Box yet: {boxapi.BG.error}")
    elif boxapi.BG.last_ok:
        b3.caption("Last upload check: " + time.strftime("%H:%M:%S", time.localtime(boxapi.BG.last_ok)))
    with st.expander("Box app, folder links and settings file name"):
        if _api_form("dlg"):
            st.rerun()
    st.markdown("**Job notes file name**")
    nn_ = st.text_input("Notes file name", value=S.get("notes_file", "job_notes.json"), key="api_notes_name", label_visibility="collapsed")
    if nn_.strip() and nn_.strip() != S.get("notes_file", "job_notes.json"):
        persist(notes_file=nn_.strip() if nn_.strip().lower().endswith(".json") else nn_.strip() + ".json")
        st.rerun(scope="fragment")
    a1, a2 = st.columns([3, 2], vertical_alignment="center")
    a1.toggle("Sync the payment history automatically after every change", value=bool(S.get("hist_auto", True)), key="t_hist_auto",
              on_change=lambda: persist(hist_auto=st.session_state["t_hist_auto"]))
    if a2.button("Sync history now", key="hist_now"):
        r = _hist_sync()
        st.session_state.setdefault("dlg_msgs", []).append(r["msg"] or "History is already in sync.")
        st.rerun(scope="fragment")
    hs = st.session_state.get("hist_status") or {}
    if hs.get("status") == "error":
        st.error(hs["msg"])
    elif (S.get("hist_sync") or {}).get("at"):
        st.caption(f"History last checked: {S['hist_sync']['at'].replace('T', ' ')}")
    _fs = c.folder_sources(S.get("box_data_dir", ""))
    st.caption("Data files: " + " · ".join(f"{t_} {'✓ ' + Path(_fs[k_]).name if k_ in _fs else '✗ not found'}" for k_, t_ in (("js", "Jobsites"), ("co", "ChangeOrders"), ("jf", "Invoices"))))
    st.divider()


def _box_section():
    if USE_API:
        return _box_api_section()
    st.markdown("##### Box (shared folders)")
    st.caption("Install/sign in to **Box Drive** on this computer: the Box folders then appear as normal folders and the app reads them with YOUR Box login "
               "(the Box permission belongs to you, not to the app). The app never stores a Box password.")
    for key, title, hint in (("box_data", "Data folder: Jobsites.xlsx, ChangeOrders.xlsx, Invoices.xlsx", "box_data_dir"),
                             ("box_hist", "History sync folder: where commission_history_latest.json is kept", "box_hist_dir")):
        if f"p_{key}" not in st.session_state:
            st.session_state[f"p_{key}"] = S.get(hint, "")
        st.markdown(f"**{title}**")
        b1, b2, b3 = st.columns([6, 1.5, 1.5], vertical_alignment="center")
        b1.text_input("Folder", key=f"p_{key}", label_visibility="collapsed", placeholder="C:\\Users\\…\\Box\\…")
        b2.button("Browse…", key=f"brd_{key}", on_click=_browse_dir, args=(key,))
        if b3.button("Use this folder", key=f"usd_{key}", type="primary"):
            persist(**{hint: st.session_state[f"p_{key}"].strip().strip('"')})
            if key == "box_data":
                res = c.sync_sources(conn, S)
                persist(sigs=res["sigs"])
                st.session_state["sync_err"] = res["errors"]
                for k, v in res["loaded"].items():
                    st.session_state.setdefault("dlg_msgs", []).append(f"Loaded {c.SOURCES[k][0]}: {v.get('rows', v.get('jobs', ''))} rows")
            else:
                r = _hist_sync()
                st.session_state.setdefault("dlg_msgs", []).append(r["msg"] or "History folder set; already in sync.")
            st.rerun(scope="fragment")
    st.markdown("**Settings: keep them in a Box folder**")
    st.caption("One file in that folder holds all settings; it is read every time the app starts. The paths of this computer (folders, files, sync state) stay on this computer. "
               "While Box cannot be reached the app shows only a sign-in screen.")
    _bd = c.read_boot()
    if "p_box_set" not in st.session_state:
        st.session_state["p_box_set"] = _bd.get("box_settings_dir", "")
        st.session_state["p_box_setname"] = _bd.get("settings_file", c.DEFAULT_SETTINGS_FILE)
    s1, s2, s3 = st.columns([4, 3, 1.5], vertical_alignment="center")
    s1.text_input("Settings folder", key="p_box_set", label_visibility="collapsed", placeholder="C:\\Users\\…\\Box\\…\\Settings")
    s2.text_input("Settings file name", key="p_box_setname", label_visibility="collapsed", placeholder=c.DEFAULT_SETTINGS_FILE)
    if s3.button("Use", key="box_set_use", type="primary"):
        try:
            act = c.enable_box_settings(data_dir, st.session_state["p_box_set"], st.session_state["p_box_setname"])
            st.session_state.setdefault("dlg_msgs", []).append("Settings file created from the current settings." if act == "created"
                                                               else "Settings read from the existing file in that folder.")
            st.session_state.pop("p_box_set", None)
            st.rerun()
        except ValueError as e:
            st.error(str(e))
    sb1, sb2 = st.columns([1.6, 1.6])
    sb1.button("Browse settings folder…", key="brd_box_set", on_click=_browse_dir, args=("box_set",))
    sb2.link_button("Open settings folder on Box", boxapi.load()["urls"]["settings"])
    if c.box_settings_file():
        st.caption(f"In use: {c.box_settings_file()}")
        if st.button("Stop using Box for settings", key="box_set_off"):
            c.disable_box_settings(data_dir, S)
            st.session_state.pop("p_box_set", None)
            st.rerun()
    st.divider()
    st.markdown("**Job notes: keep them in a Box folder**")
    st.caption("The Note column of Overview is saved per job in one file (any name) and read every time the app starts. It is shown in History next to the job, never in the Excel exports. "
               "Without a folder the notes stay on this computer.")
    if "p_box_notes" not in st.session_state:
        st.session_state["p_box_notes"] = S.get("box_notes_dir", "")
        st.session_state["p_box_notesname"] = S.get("notes_file", "job_notes.json")
    n1, n2, n3 = st.columns([4, 3, 1.5], vertical_alignment="center")
    n1.text_input("Notes folder", key="p_box_notes", label_visibility="collapsed", placeholder="C:\\Users\\…\\Box\\…\\Notes")
    n2.text_input("Notes file name", key="p_box_notesname", label_visibility="collapsed", placeholder="job_notes.json")
    if n3.button("Use", key="box_notes_use", type="primary"):
        try:
            r_ = c.enable_notes_folder(data_dir, S, st.session_state["p_box_notes"], st.session_state["p_box_notesname"])
            persist(box_notes_dir=r_["box_notes_dir"], notes_file=r_["notes_file"])
            st.session_state.setdefault("dlg_msgs", []).append(f"Job notes are now kept in {r_['notes_file']} ({r_['notes']} notes).")
            st.rerun(scope="fragment")
        except ValueError as e:
            st.error(str(e))
    nb1, nb2 = st.columns([1.6, 1.6])
    nb1.button("Browse notes folder…", key="brd_box_notes", on_click=_browse_dir, args=("box_notes",))
    nb2.link_button("Open notes folder on Box", boxapi.load()["urls"]["notes"])
    st.caption(f"In use: {c.notes_path(data_dir, S)}")
    st.divider()
    bx1, bx2, bx3 = st.columns([1.6, 1.6, 1.6])
    bx1.button("Find my Box folders", key="box_find", on_click=_find_box, help="Looks for the Box Drive folders on this computer.")
    bx2.link_button("Open Box data folder", boxapi.load()["urls"]["data"], help="Opens the Box web page (sign in there if asked).")
    bx3.link_button("Open Box history folder", boxapi.load()["urls"]["hist"])
    if st.session_state.get("box_found") == {}:
        st.info("No Box Drive folder was found on this computer. Paste the folder path, or install Box Drive and sign in.")
    d_ = S.get("box_data_dir", "")
    if d_:
        got = c.folder_sources(d_) if Path(d_).is_dir() else {}
        names = {"js": "Jobsites", "co": "ChangeOrders", "jf": "Invoices"}
        st.caption("Data folder files: " + " · ".join(f"{names[k]} {'✓ ' + Path(got[k]).name if k in got else '✗ not found'}" for k in names)
                   + ". They are read again whenever Box Drive updates them.")
    if S.get("box_hist_dir"):
        a1, a2 = st.columns([3, 2], vertical_alignment="center")
        a1.toggle("Sync the payment history automatically after every change", value=bool(S.get("hist_auto", True)), key="t_hist_auto",
                  on_change=lambda: persist(hist_auto=st.session_state["t_hist_auto"]))
        if a2.button("Sync now", key="hist_now"):
            r = _hist_sync()
            st.session_state.setdefault("dlg_msgs", []).append(r["msg"] or "Already in sync.")
            st.rerun(scope="fragment")
        hs = st.session_state.get("hist_status") or {}
        if hs.get("status") == "error":
            st.error(hs["msg"])
        elif (S.get("hist_sync") or {}).get("at"):
            st.caption(f"Last checked: {S['hist_sync']['at'].replace('T', ' ')}")
    st.divider()


@st.dialog("Settings", width="large")
def settings_dialog():
    for m_ in st.session_state.pop("dlg_msgs", []):
        st.success(m_)
    _box_section()
    st.markdown("##### Data files (from the Box data folder)")
    errs = st.session_state.get("sync_err", _sync["errors"])
    _fs = c.folder_sources(S.get("box_data_dir", "")) if S.get("box_data_dir") else {}
    for key, title in (("js", "Jobsites"), ("co", "ChangeOrders"), ("jf", "Invoice Payments")):
        if errs.get(key):
            st.error(errs[key])
        elif _fs.get(key):
            st.caption(f"{title}: {_fs[key]}")
        else:
            st.caption(f"{title}: not found in the Box data folder.")
    if st.button("Reload the Box files now", key="rl_all"):
        persist(sigs={})
        st.rerun()
    st.divider()
    st.markdown("##### Rules")
    r1, r2 = st.columns(2)
    t_ = r1.number_input("Tolerance around 50% (±%)", 0.0, 20.0, float(S["tol"] * 100), 0.5)
    f_ = r2.number_input("Final when reached ≥ (%)", 90.0, 100.0, float(S["final_min"] * 100), 0.5)
    persist(tol=t_ / 100, final_min=f_ / 100)
    st.divider()
    st.markdown("##### Data folder")
    st.caption("Where the payment history and settings are stored (history file: payout_history.db).")
    d1, d2 = st.columns([6, 2], vertical_alignment="center")
    nd = d1.text_input("Data folder", value=data_dir, label_visibility="collapsed")
    if d2.button("Switch folder", disabled=nd.strip() == data_dir):
        c.write_boot(data_dir=nd.strip())
        st.session_state.pop("dlg_open", None)
        st.rerun()
    st.divider()
    if st.button("Done", type="primary", key="dlg_done"):
        st.rerun()                                        # full rerun: the page picks up everything changed here
    st.caption("Closing this window with × works too; the page refreshes the next time you click something.")


def quit_app():
    import os
    import threading
    st.success("The program has stopped. You can close this browser tab.")
    st.session_state.clear()
    threading.Timer(0.8, os._exit, args=(0,)).start()
    st.stop()


# ---------- header: title · sections · settings / quit
st.markdown("""<style>
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="collapsedControl"], [data-testid="stHeader"], [data-testid="stToolbar"] {display:none;}
.block-container {padding-top: 1rem; max-width: 100%; padding-left: 2rem; padding-right: 2rem;}
h1 {font-weight: 800; letter-spacing: -0.5px; margin-bottom: 0;}
[data-testid="stRadio"] [role="radiogroup"] {gap: .25rem; flex-wrap: wrap; justify-content: center;}
[data-testid="stRadio"] [role="radiogroup"] label {padding: .35rem .8rem; border-radius: .6rem; cursor: pointer;}
[data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) {background: rgba(128,128,128,.18); font-weight: 600;}
[data-testid="stVerticalBlockBorderWrapper"] {border-radius: .9rem;}
</style>""", unsafe_allow_html=True)
PAGES = ["Overview", "Review", "CO adjustments", "History", "Excluded jobs", "All jobs"]
PAGE_SUB = {"Overview": "Jobs by progress: tick to add to pay, then check them in Review.",
            "Review": "Check what is waiting, pick the pay cycle and move it to the history.",
            "CO adjustments": "Final payments whose change orders changed after they were paid.",
            "History": "Everything already paid, by cycle and salesperson. Export, import and fix mistakes here.",
            "Excluded jobs": "Jobs hidden from every table.",
            "All jobs": "Every job in the data with its state and commission rate."}
hc1, hc2, hc3, hc4 = st.columns([2.3, 6, 0.55, 0.55], vertical_alignment="center")
hc1.markdown("#### Commission Tracker")
page = hc2.radio("Section", PAGES, horizontal=True, label_visibility="collapsed", key="page",
                 format_func=lambda p: f"Review ({len(st.session_state.get('staged', {}))})" if p == "Review" and st.session_state.get("staged") else p)
if hc3.button("⚙", help="Settings: data files, rules, data folder", key="btn_settings", width="stretch"):
    settings_dialog()
if not boxapi.IN_BROWSER and hc4.button("⏻", help="Quit the program", key="btn_quit", width="stretch"):
    quit_app()
_errs = {**_sync["errors"], **st.session_state.get("sync_err", {})}
_hs_now = st.session_state.get("hist_status") or {}
if _errs or _hs_now.get("status") == "error":
    with st.container(border=True):
        for _m in list(_errs.values()) + ([_hs_now["msg"]] if _hs_now.get("status") == "error" else []):
            st.warning(_m)
        e1, e2, e3 = st.columns([1.6, 1.6, 4])
        e1.link_button("Open Box in the browser", boxapi.load()["urls"]["data"], help="Sign in to Box here, then let Box Drive sync, then reload this page.")
        if e2.button("Try again", key="err_retry"):
            st.session_state.pop("sync_err", None)
            _load_all = c.sync_sources(conn, S, force=False)
            persist(sigs=_load_all["sigs"])
            st.rerun()
        e3.caption("Box permissions belong to the person signed in, not to this app: sign in to Box (browser and Box Drive), then press Try again.")
st.markdown(f"# {page}")
st.caption(PAGE_SUB[page])

# ---------- filter bar: search · salesperson · status · job filter file
sales = sorted({r["salesperson"] for r in conn.execute("SELECT salesperson FROM jobs") if r["salesperson"]})
STATUS = {"No status filter": None, "Under 50%": "WAITING", "~50% reached": "READY_50", "Past 50%, unpaid": "MISSED_50",
          "50% paid, waiting for 100%": "PREPAID", "100% reached, Final due": "READY_FINAL", "Fully paid": "FINAL_PAID", "No Contract Price": "NO_INVOICE"}
INV_CYCLES = c.invoice_cycles(conn)                      # pay cycles that contain at least one invoice payment (newest first)
_opts = ["ALL"] + INV_CYCLES
_want_c = S.get("invoice_cycle", "AUTO")
if page == "History":                                         # History has its own filters (inside its Overview tab)
    search_q, status_f, use_filter = "", "No status filter", bool(S["use_job_filter"])
    who = [s for s in S["salespersons"] if s in sales]
    inv_cycle = _want_c if _want_c in _opts else (INV_CYCLES[0] if INV_CYCLES else "ALL")
else:
    with st.container(border=True):
        f1, f2, f3, f4, f5 = st.columns([2.8, 1.6, 1.6, 1.7, 1.2], vertical_alignment="center")
        search_q = f1.text_input("Search job", placeholder="Search job… number, customer, salesperson, change order", label_visibility="collapsed",
                                 icon=":material/search:", key="q", help="Searches all jobs, ignoring the filters and exclusions on the right.")
        who = f2.multiselect("Salesperson", sales, default=[s for s in S["salespersons"] if s in sales], placeholder="No salesperson filter",
                             label_visibility="collapsed", key="who")
        status_f = f3.selectbox("Status", list(STATUS), label_visibility="collapsed", key="status_f", help="Applies to the search results.")
        _idx = _opts.index(_want_c) if _want_c in _opts else (1 if INV_CYCLES else 0)
        inv_cycle = f4.selectbox("Invoice pay cycle", _opts, index=_idx, label_visibility="collapsed", key="inv_cycle_sel",
                                 format_func=lambda x: "All pay dates" if x == "ALL" else f"Paid {c.cycle_label(x)}",
                                 help="Overview shows only the jobs that have an invoice payment dated inside this cycle (cycle A = 1–15, cycle B = 16–end of month).")
        use_filter = f5.toggle("Invoice filter", value=bool(S["use_job_filter"]),
                               help="Only show the jobs of the invoice file (inside the chosen pay cycle). Turn off to show every job.")
if page != "History" and "jf" in (S.get("sigs") or {}) and not INV_CYCLES:
    st.warning("The invoice file is loaded but no payment dates were read from it. It needs the columns Job, Date paid and Payment amount "
               "(⚙ Settings → Box → Reload the Box files now). Until then the pay-cycle filter cannot be used.")
if page != "History":
    persist(salespersons=who, use_job_filter=use_filter, **({"invoice_cycle": inv_cycle} if INV_CYCLES else {}))

tol, final_min = float(S["tol"]), float(S["final_min"])
FILT = c.invoice_jobs(conn, None if inv_cycle == "ALL" else inv_cycle) if use_filter else None
PAID_IN = c.invoice_paid_in_cycle(conn, inv_cycle) if (use_filter and inv_cycle != "ALL" and INV_CYCLES) else {}

EXC = set(S["excluded_jobs"])
_all = c.job_overview(conn, tol, final_min, None, EXC, include_excluded=True, overrides=S.get("overrides") or {})   # computed once for the whole page
_want = {c.norm(x) for x in who}
by_saler = lambda rows: [r for r in rows if not _want or c.norm(r["salesperson"]) in _want]
ov = [r for r in by_saler(_all) if not r["excluded"]]
ov_all_states = ov                                           # used by the summary line
in_filter = lambda r: FILT is None or r["job_no"] in FILT      # the filter file applies to every job in Overview (50% + Final), not to CO adjustments

# ---------- summary: explains why a table can be empty
if page != "History":
    if not _all:
        st.info("No data yet: open Settings (⚙) and choose the Jobsites.xlsx file (it must have a Contract Price column).")
    else:
        _by = {}
        for _r in ov:
            if _r["state"] in ("READY_50", "MISSED_50", "READY_FINAL") and not in_filter(_r):
                continue
            _by[_r["state"]] = _by.get(_r["state"], 0) + 1
        _hidden_sp = len([r for r in _all if r["job_no"] not in EXC]) - len(ov_all_states)
        _nocon = len([r for r in _all if r["state"] == "NO_INVOICE"])
        st.caption(f"{len(_all)} jobs in the data · showing {len(ov)} · hidden by Salesperson filter: {max(_hidden_sp, 0)} "
                   f"· excluded: {len(EXC)} · no Contract Price: {_nocon} · "
                   f"~50%: {_by.get('READY_50', 0)} · past 50% unpaid: {_by.get('MISSED_50', 0)} · "
                   f"under 50%: {_by.get('WAITING', 0)} · 50% paid: {_by.get('PREPAID', 0)} · Final ready: {_by.get('READY_FINAL', 0)}")
        if _nocon:
            _jw = c.jobs_without_contract(conn)
            _blank = len([x for x in _jw if x["reason"].startswith("Contract")])
            st.warning(f"{_nocon} jobs have no Contract Price: {_blank} have a blank Contract Price cell in the latest file, "
                       f"{len(_jw) - _blank} are not in the latest Jobsites file. See the list in the All jobs tab.")
        if who and _hidden_sp > 0 and not ov:
            st.warning("The Salesperson filter in the sidebar is hiding every job. Remove some names to see more.")

def save_upload(f):
    tmp = Path(tempfile.mkdtemp()) / f.name
    tmp.write_bytes(f.getvalue())
    return tmp


def pay_target(key):
    """Chosen right when moving payments to the history: which pay cycle, and the actual paid date (optional)."""
    cur = c.cycle_of(now)
    c1, c2 = st.columns(2)
    cyc = c1.selectbox("Pay cycle to record these payments in", CYCLES, index=CYCLES.index(cur) if cur in CYCLES else 0,
                       format_func=label, key=f"pc_{key}")
    pd_ = c2.date_input("Actual paid date (optional)", value=None, key=f"pd_{key}")
    return cyc, (pd_.isoformat() if pd_ else None)


# ---------- waiting list for Review (kept across tabs): {"job|kind": payment}
STAGED = st.session_state.setdefault("staged", {})
KIND_NAME = {c.PREPAID: "50%", c.FINAL: "Final"}
# jobs added by hand from Search into the 50% / Final tables (they show there even if the filters hide them)
PINNED = st.session_state.setdefault("pinned", set())                  # {(job_no, kind)}
PIN_TABLE = {c.PREPAID: "ov_t2", c.FINAL: "ov_t3"}


def co_ignore_box(rows, key):
    """Remove change orders for a job × salesperson (saved permanently), with a list to restore them."""
    with st.expander("Remove change orders for a job × salesperson (saved, no need to repeat next time)"):
        if rows:
            opts = {f"{r['job_no']} · {r['salesperson']}": r for r in rows}
            pick = st.selectbox("Job", list(opts), key=key + "_pick", index=None, placeholder="Pick a job…")
            if pick:
                r = opts[pick]
                dets = c.change_order_detail(conn, r["job_no"], r["salesperson"])
                st.caption(f"{len(dets)} change orders on this job. Removing means NO change order (including future ones) of job "
                           f"{r['job_no']} is deducted when calculating Final for {r['salesperson']}.")
                if c.co_ignored(conn, r["job_no"], r["salesperson"]):
                    st.info("Change orders are currently removed for this job.")
                elif st.button("Remove change orders of this job for this salesperson", key=key + "_go"):
                    c.set_co_ignore(conn, r["job_no"], r["salesperson"], True)
                    st.session_state["flash"] = [f"Removed change orders of job {r['job_no']} ({r['salesperson']}). Final amounts were recalculated."]
                    st.rerun()
        lst = c.co_ignore_list(conn)
        if lst:
            st.markdown("**Currently removed**")
            for x in lst:
                c1, c2 = st.columns([4, 1])
                c1.write(f"{x['job_no']} · {x['salesperson']} · since {x['created_at']}")
                if c2.button("Restore", key=f"{key}_undo_{x['job_no']}_{x['salesperson']}"):
                    c.set_co_ignore(conn, x["job_no"], x["salesperson"], False)
                    st.session_state["flash"] = [f"Restored change orders of job {x['job_no']}."]
                    st.rerun()


def save_manual(job, field, new, orig):
    """Remember a hand-edited Contract Price / Received / Rate for a job (kept until reset; Jobsites updates do not overwrite it).
    Setting the value back to the file value removes the edit. A Rate edit is applied to the job's saved rate."""
    ov_ = {k: {f: dict(e) for f, e in v.items()} for k, v in (S.get("overrides") or {}).items()}
    cur = ov_.get(job, {}).get(field)
    base = cur["orig"] if cur else orig
    if new is None or abs(float(new) - float(base or 0.0)) < 1e-9:
        ov_.get(job, {}).pop(field, None)
        if not ov_.get(job):
            ov_.pop(job, None)
        new = base
    else:
        ov_.setdefault(job, {})[field] = {"v": float(new), "orig": base}
    if field == "rate" and new is not None:
        c.set_rate(conn, job, float(new))
    persist(overrides=ov_)


def reset_manual(job):
    ov_ = dict(S.get("overrides") or {})
    for f, e in (ov_.get(job) or {}).items():
        if f == "rate" and e.get("orig") is not None:
            c.set_rate(conn, job, float(e["orig"]))
    ov_.pop(job, None)
    persist(overrides=ov_)


def ov_table(title, rows, mode, key, intro=""):
    """mode: None = view only; PREPAID = tick Add to pay 50%; FINAL = tick Add to pay Final."""
    st.subheader(f"{title} ({len(rows)})")
    if intro:
        st.caption(intro)
    if not rows:
        st.info("No jobs.")
        return
    recs = []
    for r in rows:
        jn = r["job_no"]
        rec = {"Detail": False, "Job": jn, "Job name": r["job_name"], "Salesperson": r["salesperson"], "Contract Price": r["contract"],
               "Received": r["received"], "% paid": round(r["pct"] * 100, 1) if r["pct"] is not None else None}
        if mode is not None:                                   # 50% and Final tables also show the Jobsites Status column (+ invoice paid in the chosen cycle)
            rec = {**{k: v for k, v in rec.items() if k != "% paid"}, "Status (Jobsites)": r.get("status") or "—", "% paid": rec["% paid"]}
            if PAID_IN:
                rec["Invoice paid in cycle"] = PAID_IN.get(jn)
        if mode is None:
            if r["state"] == "WAITING":
                rec["Still needed to reach 50%"] = max(0.0, r["contract"] * 0.5 - (r["received"] or 0.0))
        else:
            sk = STAGED.get(f"{jn}|{mode}")
            if mode == c.PREPAID:
                sg = r.get("prepay_suggested", r["suggested"])
                grp = early_reason(r, mode, final_min, tol) or "~50% reached" if r["state"] == "READY_50" else "Also at 100% (Final table too)" if r["state"] == "READY_FINAL" else "Past 50%"
                rec = {"Add to pay": sk is not None or jn in st.session_state.get(f"{key}_ticks", ()), **rec, "Group": grp,
                       "Rate": r["rate"], "Suggested": sg, "Amount to pay (editable)": sk["amount"] if sk else sg}
            else:
                calc = r["calc"]
                rec = {"Add to pay": sk is not None or jn in st.session_state.get(f"{key}_ticks", ()), **rec, "Final Payment": calc["final_payment"], "Sales Tax": calc["tax"],
                       "Change Orders": calc["change_orders"], "Net Contract": calc["net"], "Rate": calc["rate"],
                       "Total Commission": calc["total_commission"], "Paid Portion": calc["already_paid"],
                       "Suggested": calc["balance"], "Amount to pay (editable)": sk["amount"] if sk else calc["balance"]}
        rec["Note"] = note_of(jn)                               # last column of every row
        recs.append(rec)
    view = pd.DataFrame(recs)
    fmt = {k: st.column_config.NumberColumn(k, format="%.2f") for k in view.columns
           if k not in ("Detail", "Add to pay", "Job", "Job name", "Salesperson", "Group", "% paid", "Rate", "Status (Jobsites)", "Note")}
    fmt["Rate"] = st.column_config.NumberColumn("Rate", format="%.3f")
    fmt["Note"] = st.column_config.TextColumn("Note", width="large", help="Saved for the job (shared through Box); shown in History, never in the Excel exports.")
    editable = ("Detail", "Add to pay", "Amount to pay (editable)", "Contract Price", "Received", "Rate", "Note")
    byjob = {r["job_no"]: r for r in rows}
    ed = st.data_editor(view, key=f"{key}_{st.session_state.get('ov_ver', 0)}", hide_index=True, width="stretch", column_config=fmt,
                        disabled=[x for x in view.columns if x not in editable])
    _fmap = (("Contract Price", "contract", "contract_file"), ("Received", "received", "received_file"), ("Rate", "rate", None))
    _changes = []
    for col, fld, fkey in _fmap:
        if col not in view.columns:
            continue
        for i in view.index:
            a, b = view.at[i, col], ed.at[i, col]
            if pd.isna(a) and pd.isna(b):
                continue
            if pd.isna(a) != pd.isna(b) or abs(float(a) - float(b)) > 1e-9:
                jn_ = view.at[i, "Job"]
                orig = byjob[jn_][fkey] if fkey else (byjob[jn_]["manual"].get("rate") or {}).get("orig", byjob[jn_]["rate"])
                _changes.append((jn_, fld, None if pd.isna(b) else float(b), orig))
    _nchg = [(view.at[i, "Job"], "" if pd.isna(ed.at[i, "Note"]) else str(ed.at[i, "Note"])) for i in view.index
             if (view.at[i, "Note"] or "") != ("" if pd.isna(ed.at[i, "Note"]) else str(ed.at[i, "Note"]))]
    for jn_, txt in _nchg:
        c.set_note(data_dir, S, jn_, txt)
    if _changes or _nchg:                                           # hand edit: remember it, keep the ticks, redraw the tables with the new numbers
        for jn_, fld, new, orig in _changes:
            save_manual(jn_, fld, new, orig)
        if mode is not None:
            st.session_state[f"{key}_ticks"] = set(ed.loc[ed["Add to pay"], "Job"])
        st.session_state["ov_ver"] = st.session_state.get("ov_ver", 0) + 1
        st.rerun()
    if mode is not None:
        pk = ed[ed["Add to pay"]]
        st.session_state[f"{key}_live"] = set(pk["Job"])
        st.caption(f"{len(pk)} jobs ticked, total {pk['Amount to pay (editable)'].sum():,.2f} · total waiting in the Review tab: {len(STAGED)} payments.")
        if st.button("Add ticked jobs to pay", type="primary", key=key + "_add"):
            for jn in byjob:
                STAGED.pop(f"{jn}|{mode}", None)
            for _, x in pk.iterrows():
                jn, r = x["Job"], byjob[x["Job"]]
                amt, sug = float(x["Amount to pay (editable)"]), float(x["Suggested"])
                base = {"name": r["job_name"], "saler": r["salesperson"], "job": jn, "kind": mode, "amount": amt, "suggested": sug,
                        "note": "; ".join(x_ for x_ in ("manually adjusted" if abs(amt - sug) > 0.005 else "", c.manual_note(r["manual"]),
                                          early_reason(r, mode, final_min, tol)) if x_),
                        "label": KIND_NAME[mode]}
                if mode == c.PREPAID:
                    base["detail"] = {"contract": r["contract"], "rate": r["rate"], "pct": r["pct"], "suggested": sug}
                else:
                    vals = {k: r["calc"][k] for k in FIN_MAP.values()}
                    vals["balance"] = amt
                    base["detail"] = {**vals, "contract": r["contract"], "suggested": sug}
                STAGED[f"{jn}|{mode}"] = base
            st.session_state.pop(f"{key}_ticks", None)
            st.session_state["flash"] = [f"Added {len(pk)} jobs to the waiting list. Go to the Review tab to confirm before paying."]
            st.rerun()
    want = list(ed.loc[ed["Detail"], "Job"])
    for jn in want[:5]:
        with st.expander(f"Detail · {jn} · {byjob[jn]['job_name']}", expanded=True):
            show_job_detail(jn, invoices=True)
    if len(want) > 5:
        st.caption(f"Detail is shown for the first 5 of {len(want)} ticked jobs.")


def overview_page():
    rows = list(ov)                                           # already filtered by Salesperson + exclusions
    if FILT is not None:
        have = {r["job_no"] for r in _all}
        rows = [r for r in rows if r["job_no"] in FILT]
        miss = sorted(FILT - have)
        _scope = f"paid {c.cycle_label(inv_cycle)}" if (inv_cycle != "ALL" and INV_CYCLES) else "in the invoice file"
        st.markdown(f"**Invoice payments {_scope}: {len(FILT)} jobs → {len(FILT) - len(miss)} matched in Jobsites"
                    f"{', ' + str(len(miss)) + ' not matched' if miss else ''}.**")
        if miss:
            with st.expander(f"{len(miss)} jobs of the invoice file are not in Jobsites"):
                st.write(", ".join(miss))
    else:
        st.caption("All jobs are shown (no invoice file, or the 'Invoice filter' switch above is off).")
    under = [r for r in rows if r["state"] == "WAITING"]
    half = [r for r in rows if r["state"] in ("READY_50", "MISSED_50") or (r["state"] == "READY_FINAL" and r["prepaid_amount"] is None)]
    fin = [r for r in rows if r["state"] == "READY_FINAL"]
    for lst, kind in ((half, c.PREPAID), (fin, c.FINAL)):     # jobs added by hand from Search
        have_ = {r["job_no"] for r in lst}
        for r in _all:
            jn_ = r["job_no"]
            if (jn_, kind) not in PINNED or jn_ in have_ or pay_list_block(r, kind) is not None:
                continue
            if kind == c.PREPAID:                      # below the normal level: the amounts are not computed yet, same formulas
                sg = c.prepay_amount(r["contract"], r["rate"])
                lst.append({**r, "suggested": sg, "prepay_suggested": sg})
            else:
                calc = r["calc"] or c.final_calc(r["received"], r["rate"], c.deducted_change_orders(conn, jn_, r["salesperson"]),
                                                 c.paid_total(conn, jn_))
                lst.append({**r, "calc": calc, "suggested": calc["balance"]})
    other = [r for r in rows if r["state"] in ("PREPAID", "FINAL_PAID", "NO_INVOICE")]
    st.caption(f"Under 50%: {len(under)} · 50% or more, waiting to add to pay: {len(half)} · Final waiting to add to pay: {len(fin)} · other: {len(other)}")
    st.caption("You can edit Contract Price, Received and Rate directly in the tables (Rate as a decimal: 0.10 = 10%). "
               "The edit is kept, and noted on the payment in History.")
    ov_table("1. Under 50% (progress only)", under, None, "ov_t1")
    st.divider()
    ov_table("2. 50% or more, waiting to Add to pay", half, c.PREPAID, "ov_t2",
             "Jobs at ~50% (within tolerance) and jobs past 50% that have not been paid. Tick 'Add to pay', then press the button below the table.")
    st.divider()
    ov_table("3. Final, waiting to Add to pay", fin, c.FINAL, "ov_t3",
             "Jobs that reached 100% (a job whose 50% was never paid is here too, with Paid Portion 0). Tick 'Add to pay', then press the button below the table.")
    co_ignore_box(fin, "ov_coi")
    if PINNED:
        with st.expander(f"Jobs added from Search ({len(PINNED)})"):
            for jn_, kind in sorted(PINNED):
                a1, a2 = st.columns([6, 1], vertical_alignment="center")
                a1.write(f"**{jn_}** · {KIND_NAME[kind]} table")
                if a2.button("Remove", key=f"unpin_{jn_}_{kind}"):
                    PINNED.discard((jn_, kind))
                    STAGED.pop(f"{jn_}|{kind}", None)
                    st.session_state["ov_ver"] = st.session_state.get("ov_ver", 0) + 1
                    st.rerun()
    manual_edits_box()
    if other:
        st.divider()
        with st.expander(f"Other jobs of the invoice filter ({len(other)}): 50% paid waiting for 100%, fully paid, missing Contract Price"):
            lab = c.WHERE_TEXT
            _ot = pd.DataFrame([{"Job": r["job_no"], "Job name": r["job_name"], "Salesperson": r["salesperson"],
                                        "Contract Price": r["contract"], "Received": r["received"],
                                        "% paid": round(r["pct"] * 100, 1) if r["pct"] is not None else None,
                                        "Progress": lab[r["state"]], "50% paid": r["prepaid_amount"], "Final paid": r["final_amount"], "Note": note_of(r["job_no"])}
                                       for r in other])
            _oe = st.data_editor(_ot, hide_index=True, width="stretch", key=f"ov_other_{st.session_state.get('ov_ver', 0)}",
                                 disabled=[k for k in _ot.columns if k != "Note"],
                                 column_config={"Note": st.column_config.TextColumn("Note", width="large")})
            _on = [(_ot.at[i, "Job"], "" if pd.isna(_oe.at[i, "Note"]) else str(_oe.at[i, "Note"])) for i in _ot.index
                   if (_ot.at[i, "Note"] or "") != ("" if pd.isna(_oe.at[i, "Note"]) else str(_oe.at[i, "Note"]))]
            for jn_, txt in _on:
                c.set_note(data_dir, S, jn_, txt)
            if _on:
                st.session_state["ov_ver"] = st.session_state.get("ov_ver", 0) + 1
                st.rerun()


def manual_edits_box():
    ov_ = S.get("overrides") or {}
    if not ov_:
        return
    st.divider()
    with st.expander(f"Manual edits ({len(ov_)} jobs): values changed by hand in the tables above"):
        st.caption("These values replace the ones from the files until you reset them. They appear only as a note on the payment in History, never in the Excel exports.")
        for jn_, ent in list(ov_.items()):
            m1, m2 = st.columns([6, 1], vertical_alignment="center")
            m1.write(f"**{jn_}** · " + c.manual_note(ent).replace("Manual edit: ", ""))
            if m2.button("Reset", key=f"mreset_{jn_}"):
                reset_manual(jn_)
                st.session_state["ov_ver"] = st.session_state.get("ov_ver", 0) + 1
                st.rerun()


def confirm_page():
    st.subheader("Review before paying")
    if not STAGED:
        st.info("Nothing is waiting for review. Go to the Overview tab, tick 'Add to pay' and press the button below the table.")
        return
    rec_cycle, paid_date = pay_target("rv")
    st.caption("To change an amount, go back to Overview.")
    view = pd.DataFrame([{"Confirm": True, "Type": v["label"], "Job": v["job"], "Job name": v["name"], "Salesperson": v["saler"],
                          "Suggested": v["suggested"], "Amount": v["amount"], "Note": v["note"], "_k": k} for k, v in STAGED.items()])
    fmt = {k: st.column_config.NumberColumn(k, format="%.2f") for k in ("Suggested", "Amount")}
    ed = st.data_editor(view, key=f"cf_ed_{len(STAGED)}", hide_index=True, width="stretch", column_config={**fmt, "_k": None},
                        disabled=[x for x in view.columns if x != "Confirm"])
    ok = ed[ed["Confirm"]]
    g = ok.groupby(["Salesperson", "Type"])["Amount"].sum().reset_index()
    st.dataframe(g, hide_index=True, width="stretch", column_config={"Amount": st.column_config.NumberColumn(format="%.2f")})
    st.markdown(f"**Total {len(ok)} payments: {ok['Amount'].sum():,.2f}**")
    both = sorted({v["job"] for k, v in STAGED.items() if v["kind"] == c.PREPAID and f"{v['job']}|{c.FINAL}" in STAGED
                   and ((ok["Job"] == v["job"]).sum() > 1)})
    if both:
        st.error("These jobs are ticked for BOTH 50% and Final: " + ", ".join(both) + ". Paying both would pay the commission twice "
                 "(the Final does not know about a 50% paid in the same batch). Untick one of them.")
    sure = st.checkbox("I have checked the payments above", key=f"cf_sure_{len(STAGED)}")   # key changes with the list -> tick resets
    c1, c2, c3 = st.columns(3)
    if c1.button("Move to history (paid)", type="primary", disabled=not sure or ok.empty or bool(both), key="cf_ok"):
        msgs = []
        for _, x in ok.sort_values("Type", key=lambda s: s.map({"50%": 0, "Final": 1})).iterrows():   # 50% before Final
            v = STAGED[x["_k"]]
            try:
                c.record_payout(conn, v["job"], v["kind"], float(v["amount"]), rec_cycle, v["note"], v["detail"], paid_date=paid_date)
                msgs.append(f"{v['job']} ({v['label']}): recorded {float(v['amount']):,.2f}")
                STAGED.pop(x["_k"], None)
            except ValueError as e:
                msgs.append(str(e))
        st.session_state["flash"] = msgs
        st.rerun()
    if c2.button("Remove unticked rows from the waiting list", key="cf_drop"):
        for k in ed[~ed["Confirm"]]["_k"]:
            STAGED.pop(k, None)
        st.rerun()
    if c3.button("Clear the waiting list", key="cf_clear"):
        STAGED.clear()
        st.rerun()


def co_table(jn, sp, key):
    """Change orders of one job with a 'Deduct' tick per CO (all eligible ones ticked by default). Unticked = not deducted; saved for next time."""
    det = c.change_order_detail(conn, jn, sp)
    if not det:
        st.caption("This job has no change orders.")
        return
    df = pd.DataFrame([{"Deduct": x["deduct"], "CO": x["co_id"], "Title": x["title"], "Total price": x["total_price"], "Status": x["status"],
                        "Created by": x["created_by"], "CO created": x["created_date"] or "—", "Status changed": x["status_date"] or "—",
                        "Treatment": x["treatment"]} for x in det])
    ed = st.data_editor(df, key=f"cot_{key}_{jn}", hide_index=True, width="stretch",
                        disabled=[k for k in df.columns if k != "Deduct"],
                        column_config={"Total price": st.column_config.NumberColumn(format="%.2f")})
    tot = sum(x["total_price"] for x, t in zip(det, ed["Deduct"]) if x["eligible"] and t)
    st.caption(f"Ticked = deducted from Final: {tot:,.2f}. Only approved change orders made by someone other than the salesperson can be ticked; "
               "the rest are shown for information.")
    chg = [(x["co_id"], not t) for x, t in zip(det, ed["Deduct"]) if x["eligible"] and (not t) != (not x["deduct"])]
    if chg and st.button("Save change order selection", key=f"cos_{key}_{jn}", type="primary"):
        for co_id, skip in chg:
            c.set_co_skip(conn, jn, co_id, skip)
        st.session_state["flash"] = [f"Job {jn}: change order selection saved. Final amounts were recalculated."]
        st.rerun()


def co_breakdown(items):
    """items: [(job_no, salesperson)] -> every change order with a Deduct tick."""
    st.markdown("**Change order details**")
    for jn, sp in items:
        co_table(jn, sp, "bd")


def invoice_table(jn):
    """Read-only list of the job's invoices with a totals row. Shown on screen only: never exported, never saved in the payment history."""
    inv = c.job_invoices(conn, jn)
    if not inv:
        st.caption("No invoices found for this job in the Invoices file.")
        return
    cols = {"Title": "title", "Status": "status", "Total Price": "total_price", "Amount Paid": "amount_paid", "Invoice Balance": "balance",
            "Date Paid": "date_paid", "CreatedBy": "created_by", "CreatedDate": "created_date"}
    show = lambda v: "" if v is None else f"{v:,.2f}" if isinstance(v, float) else str(v)      # text cells: a missing value stays blank
    rows = inv + [{"title": "TOTAL", **c.invoice_totals(inv)}]
    st.dataframe(pd.DataFrame([{k: show(x.get(f)) for k, f in cols.items()} for x in rows]), hide_index=True, width="stretch",
                 column_config={k: st.column_config.TextColumn(k, alignment="right") for k, f in cols.items() if f in c.INVOICE_SUMS})
    if any(v in (x["status"] or "").lower() for x in inv for v in ("void", "cancel")):
        st.caption("The totals include void / cancelled invoices.")


def show_job_detail(jn, invoices=False):
    """Everything about one job: created date, salesperson, PM, contract, % complete, change orders, invoices (Overview only), payment history."""
    info = c.job_info(conn, jn)
    if not info:
        st.warning("No data found for this job.")
        return
    dash = lambda v: v if v not in (None, "") else "—"
    money = lambda v: f"{v:,.2f}" if isinstance(v, (int, float)) else "—"
    con, rec = info["contract"], info["received"]
    st.markdown(f"### {info['job_no']} · {dash(info['job_name'])}")
    c1, c2, c3 = st.columns(3)
    c1.metric("Project created", dash(info["created_date"]))
    c2.metric("Salesperson", dash(info["salesperson"]))
    c3.metric("Project Manager", dash(info["project_manager"]))
    c1.metric("Contract Price", money(con))
    c2.metric("Payments Received", money(rec))
    c3.metric("% complete", f"{rec / con * 100:.1f}%" if con and rec is not None else "—")
    st.caption(f"Job type: {dash(info['job_type'])} · Status: {dash(info['status'])} · "
               f"Amount Invoiced: {money(info['invoiced'])} · Rate: {info['rate']:.0%}")
    if not info["created_date"]:
        st.caption("No project created date yet: upload Jobsites.xlsx again (the newer export has a Created column).")
    st.markdown("**Change Orders**")
    co_table(info["job_no"], info["salesperson"], "jd")
    if any(not x["created_date"] for x in info["change_orders"]):
        st.caption("Some CO dates are missing: the ChangeOrders file may be older than its latest export.")
    if invoices:
        st.markdown("**Invoices**")
        invoice_table(info["job_no"])
    st.markdown("**Payment history**")
    if info["payouts"]:
        st.dataframe(pd.DataFrame([{"Type": x["kind"], "Amount": x["amount"], "Paid date": dash(x["paid_date"]), "Cycle": label(x["cycle"]),
                                    "Note": x["note"], "Recorded at": x["created_at"]} for x in info["payouts"]]),
                     hide_index=True, width="stretch", column_config={"Amount": st.column_config.NumberColumn(format="%.2f")})
    else:
        st.caption("Nothing paid yet.")


def job_detail_panel(rows, key):
    """Row-selectable table (click a row) -> shows that job's details below."""
    st.divider()
    st.markdown("**Job details** — click a row to view")
    pick = pd.DataFrame({"Job": [r["job_no"] for r in rows], "Customer": [r["job_name"] for r in rows],
                         "Sales": [r["salesperson"] for r in rows]})
    ev = st.dataframe(pick, key=key, on_select="rerun", selection_mode="single-row", hide_index=True, width="stretch")
    sel = ev.selection.rows
    if not sel:
        st.caption("No row selected.")
        return
    show_job_detail(rows[sel[0]]["job_no"])


def add_from_search(found):
    """Put one of the jobs found into the 50% or Final table of Overview."""
    byno = {r["job_no"]: r for r in _all}
    opts = {f"{r['job_no']} · {r['job_name'] or ''}": byno[r["job_no"]] for r in found if r["job_no"] in byno}
    if not opts:
        return
    st.markdown("**Add a found job to a pay table**")
    s1, s2, s3 = st.columns([4, 1.5, 1.5], vertical_alignment="center")
    pick = s1.selectbox("Job to add", list(opts), index=0 if len(opts) == 1 else None, placeholder="Pick a job…",
                        label_visibility="collapsed", key="sr_pick")
    if not pick:
        return
    r = opts[pick]
    jn, notes = r["job_no"], []
    for col, kind in ((s2, c.PREPAID), (s3, c.FINAL)):
        why = pay_list_block(r, kind)
        if why:
            notes.append(f"{KIND_NAME[kind]}: {why}.")
        if col.button(f"Add to {KIND_NAME[kind]} list", key=f"sr_add_{kind}", disabled=bool(why), width="stretch"):
            PINNED.add((jn, kind))
            for k_, t in PIN_TABLE.items():                       # keep what is already ticked, tick the added job
                st.session_state[f"{t}_ticks"] = st.session_state.get(f"{t}_live", set()) | ({jn} if k_ == kind else set())
            st.session_state["ov_ver"] = st.session_state.get("ov_ver", 0) + 1
            st.session_state["flash"] = [f"Job {jn} is now ticked in the {KIND_NAME[kind]} table of Overview. "
                                         "Press 'Add ticked jobs to pay' below that table."]
            st.rerun()
    if notes:
        st.caption(" ".join(notes))
    early = [KIND_NAME[k] for k in (c.PREPAID, c.FINAL) if not pay_list_block(r, k) and early_reason(r, k, final_min, tol)]
    if early:
        st.warning(f"Job {jn} is only {r['pct']:.1%} paid: adding it to the {' / '.join(early)} list pays early. "
                   "An early Final is calculated on the money received so far and can come out negative; "
                   "later payments then show in CO adjustments.")


def search_results():
    _res = c.search_jobs(conn, search_q, tol, final_min, EXC, match_all=bool(STATUS[status_f]))
    if STATUS[status_f]:
        _res = [r for r in _res if r['state'] == STATUS[status_f]]
    st.markdown(f"#### Search results: {len(_res)} jobs")
    if not _res:
        st.caption("No jobs found.")
    else:
        _dash = lambda v: v if v not in (None, "") else "—"
        _pay = lambda p: (f"{p['amount']:,.2f} · {label(p['cycle'])} · paid {_dash(p.get('paid_date'))}" if p else "not paid")
        _by_cycle = {cy: c.invoice_paid_in_cycle(conn, cy) for cy in INV_CYCLES}      # INV_CYCLES is newest first
        def _shown(r):
            """Is this job shown in the Overview tables, and if not, why."""
            if r["state"] not in ("READY_50", "MISSED_50", "READY_FINAL"):
                return "—"
            why = []
            if r["job_no"] in EXC:
                why.append("excluded")
            if _want and c.norm(r["salesperson"]) not in _want:
                why.append("Salesperson filter in the sidebar")
            if use_filter and FILT is not None and r["job_no"] not in FILT:
                why.append(cycle_reason(r["job_no"], inv_cycle, _by_cycle))
            return "Yes" if not why else "NO, hidden because: " + "; ".join(why)

        st.dataframe(pd.DataFrame([{"Job": r["job_no"], "Job name": _dash(r["job_name"]), "Saler": _dash(r["salesperson"]),
                                    "% paid": round(r["pct"] * 100, 1) if r["pct"] is not None else None,
                                    "Status": r["where"], "Shown in Overview?": _shown(r),
                                    "50% paid": _pay(r["prepaid"]), "Final paid": _pay(r["final"])}
                                   for r in _res[:200]]), hide_index=True, width="stretch",
                     column_config={"Shown in Overview?": st.column_config.TextColumn("Shown in Overview?", width="large")})
        if len(_res) > 200:
            st.caption(f"Showing the first 200 of {len(_res)} results; type something more specific.")
        _hidden = [r for r in _res[:5] if _shown(r).startswith("NO")]
        for r in _hidden:                                   # full text under the table: a long reason is cut off inside a cell
            st.info(f"{r['job_no']}: {_shown(r)}")
        add_from_search(_res[:200])
        _cos = [(r["job_no"], r["salesperson"]) for r in _res[:20]]
        _det = [d for jn, sp in _cos for d in c.change_order_detail(conn, jn, sp)]
        if _det:
            st.markdown("**Change orders of the jobs found**" + (" (first 20 jobs)" if len(_res) > 20 else ""))
            st.dataframe(pd.DataFrame(_det).rename(columns={"job_no": "Job", "co_id": "CO", "title": "Title", "total_price": "Total price",
                                                            "status": "Status", "created_by": "Created by", "treatment": "Treatment"}),
                         hide_index=True, width="stretch", column_config={"Total price": st.column_config.NumberColumn(format="%.2f")})
        else:
            st.caption("The jobs found have no change orders.")
    st.divider()



if search_q.strip() or STATUS[status_f]:
    search_results()

if page == "Overview":
    overview_page()
if page == "Review":
    confirm_page()
if page == "CO adjustments":
    adj = c.adjustments(conn, who, EXC)
    if adj:
        st.dataframe(pd.DataFrame([{"Job": x["job_no"], "Sales": x["salesperson"],
                                    "Final Payment": x["calc"]["final_payment"], "Sales Tax": x["calc"]["tax"],
                                    "Previous deduct CO": x["prev_change_orders"],
                                    "Change Orders Net out": x["calc"]["change_orders"], "Net Contract": x["calc"]["net"],
                                    "Rate": x["calc"]["rate"], "Total Commission": x["calc"]["total_commission"],
                                    "Paid Portion (paid so far)": x["calc"]["already_paid"],
                                    "Balance (+ pay more / − take back)": x["delta"]} for x in adj]),
                     hide_index=True, width="stretch")
        job_detail_panel([{"job_no": x["job_no"], "job_name": (c.job_info(conn, x["job_no"]) or {}).get("job_name"),
                           "salesperson": x["salesperson"]} for x in adj], "sel_adj")
        co_ignore_box([{"job_no": x["job_no"], "salesperson": x["salesperson"]} for x in adj], "adj_coi")
        jn = st.selectbox("Job", [x["job_no"] for x in adj])
        d0 = next(x for x in adj if x["job_no"] == jn)
        co_breakdown([(jn, d0["salesperson"])])
        rec_cycle, paid_date = pay_target("adj")
        amt = st.number_input("Adjustment amount (editable)", value=round(float(d0["delta"]), 2), step=1.0, format="%.2f")
        if st.button("Record adjustment"):
            c.record_payout(conn, jn, c.ADJUST, amt, rec_cycle, "CO adjustment",
                            {**d0["calc"], "suggested": d0["delta"]}, paid_date=paid_date)
            st.session_state["flash"] = [f"{jn}: recorded {amt:,.2f}"]
            st.rerun()
    else:
        st.info("No adjustments.")
if page == "History":
    t_ov, t_ex, t_im = st.tabs(["Overview", "Export", "Import"])
    with t_ex:
        st.markdown("#### History (app)")
        st.caption("Export saves the whole payment history (payments, reverted payments and the 'remove change orders' choices) into one file. "
                   "Copy that file to the other computer and import it there. Importing normally only ADDS what is missing (it never overwrites or deletes); "
                   "tick 'Replace the whole history' to delete the current history and use the file instead. A backup of the current history is made first either way. Importing the same file twice is safe.")
        inc_set = st.checkbox("Also include settings (excluded jobs)", value=True, key="exp_set")
        bundle = c.export_bundle(conn, {"excluded_jobs": S["excluded_jobs"]} if inc_set else {})
        st.download_button(f"Export history ({len(bundle['payouts'])} payments)", data=json.dumps(bundle, ensure_ascii=False, indent=1),
                           file_name=f"commission_history_{date.today():%Y%m%d}.json", mime="application/json", key="exp_btn")

        st.divider()
        st.markdown("#### History pay by cycle")
        _ec_all = [x for x in CYCLES if c.payouts_for(conn, x)] or CYCLES
        _ec_def = c.latest_cycle(conn)
        ecyc = st.selectbox("Pay cycle", _ec_all, index=_ec_all.index(_ec_def) if _ec_def in _ec_all else 0, format_func=label, key="exp_cycle")
        st.caption("An Overview sheet, one sheet per salesperson for the pay cycle chosen here, then an Other transactions sheet with the payments of all other cycles.")
        if ecyc is None:
            st.button("Export to Excel", disabled=True, key="exp_dis", width="stretch")
            st.caption("Choose a cycle first.")
        elif not c.payouts_for(conn, ecyc):
            st.button("Export to Excel", disabled=True, key="exp_dis2", width="stretch")
            st.caption(f"Nothing was paid in {label(ecyc)}.")
        else:
            from commission.exporter import build_cycle_workbook
            st.download_button("Export to Excel", data=build_cycle_workbook(conn, ecyc), key=f"exp_{ecyc}",
                               file_name=f"Commission_Statement_{ecyc}.xlsx", width="stretch", type="primary",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            st.caption("Includes every salesperson of the cycle (the salesperson filter is not applied).")

        st.divider()
        st.markdown("#### Sales report (by quarter)")
        st.caption("Summary, open jobs, finished jobs and one sheet per closing quarter, like the manual Sales Summary. "
                   "Closing quarter / month = date of the last invoice payment (Date paid); every approved change order has its own column.")
        if not _all:
            st.caption("Load Jobsites first (⚙ Settings).")
        else:
            if not c.has_invoice_dates(conn):
                st.warning("No invoice file with Date paid is loaded, so closed jobs have no closing quarter. Add the Invoice Payments file in ⚙ Settings.")
            _ys = sorted({x["final_date"][:4] for x in c.sales_report_rows(conn, final_min) if x["final_date"]}, reverse=True)
            yr = st.selectbox("Year", ["All years"] + _ys, key="sr_year")
            from commission.exporter import build_sales_report
            _k = f"sr_{yr}"
            if st.button("Prepare sales report", key=f"srb_{yr}", width="stretch"):       # built on click only (it takes a few seconds)
                st.session_state["sr_bytes"] = (_k, build_sales_report(conn, None if yr == "All years" else int(yr), final_min))
            _sb = st.session_state.get("sr_bytes")
            if _sb and _sb[0] == _k:
                st.download_button("Download sales report (.xlsx)", data=_sb[1], key=f"sr_dl_{yr}",
                                   file_name=f"Sales_Report_{'All' if yr == 'All years' else yr}_{date.today():%Y%m%d}.xlsx",
                                   width="stretch", type="primary", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    with t_im:
        st.markdown("#### Import a history file")
        st.caption("Replace mode overwrites the whole history on this computer with the file; the history file in the Box folder is then overwritten too (automatic sync).")
        hf2 = st.file_uploader("History file to import (.json)", type="json", key="imp_file")
        if hf2:
            try:
                bun = json.loads(hf2.getvalue().decode("utf-8"))
                pvw = c.preview_bundle(conn, bun)
            except (ValueError, KeyError, UnicodeDecodeError) as e:
                bun, pvw = None, None
                st.error(f"Cannot read this file: {e}")
            if pvw:
                st.caption(f"File exported at {pvw['exported_at']}: {pvw['new']} new payments · {pvw['same']} already here · "
                           f"{len(pvw['conflicts'])} conflicts (same job and type but a different amount; these are skipped) · "
                           f"{pvw['co_ignore_new']} new 'remove change orders' choices · {pvw['reverted_total']} reverted payments in the file.")
                if pvw["conflicts"]:
                    st.warning("Conflicts are NOT imported: " + ", ".join(f"{x['job_no']} ({x['kind']} {x['amount']:,.2f})" for x in pvw["conflicts"][:20]))
                st.dataframe(pd.DataFrame(pvw["rows"]), hide_index=True, width="stretch",
                             column_config={"Amount": st.column_config.NumberColumn(format="%.2f")})
                n_old = conn.execute("SELECT COUNT(*) FROM hist.payouts").fetchone()[0]
                rep = st.checkbox(f"Replace the whole history on this computer with this file (deletes the {n_old} payments here first; a backup is made)",
                                  value=True, key="imp_replace")
                rep_ok = (not rep) or st.checkbox("Yes, delete the current history and use this file instead", key="imp_replace2")
                if st.button("Replace history with this file" if rep else "Import into this computer", type="primary", key="imp_btn", disabled=not rep_ok):
                    if rep:                                                  # replace = the file becomes the WHOLE history, change-order choices included
                        conn.execute("DELETE FROM hist.co_ignore"); conn.execute("DELETE FROM hist.co_skip")
                    res = c.import_bundle(conn, bun, replace=rep)
                    msgs = [(f"Deleted {res['removed']} old payments. " if rep else "") +
                            f"Imported {res['added']} payments, skipped {res['skipped']}, added {res['reverted_added']} reverted payments. Backup: {res['backup']}"]
                    new_exc = sorted(set(S["excluded_jobs"]) | set((bun.get("settings") or {}).get("excluded_jobs", [])))
                    if new_exc != sorted(S["excluded_jobs"]):
                        persist(excluded_jobs=new_exc)
                        msgs.append(f"Excluded jobs merged ({len(new_exc)} total).")
                    st.session_state["flash"] = msgs
                    st.rerun()
        st.divider()
        with st.expander("Import earlier payments from an Excel file (columns Paid 50% / Paid 100%)"):
            st.caption("Column A = job no. 'Paid 100%' = Paid Portion → recorded as the Prepaid 50% already paid. "
                       "A job in the file means Final was also paid: the Final amount is NOT taken from the file; the app calculates it as usual "
                       "(Balance = Total Commission − Paid Portion, from Jobsites and ChangeOrders). "
                       "Column 'Paid 50%' is only used to infer the rate (2× Paid Portion = 10%, 4× = 5%). "
                       "Jobs not yet in Jobsites: Prepaid is recorded first; Final is recorded after you upload Jobsites and import the same file again. "
                       "Payments already in the history are always skipped, never overwritten.")
            hf = st.file_uploader("Paid file (xlsx)", type="xlsx", key="f_hist")
            hcyc = st.selectbox("Which cycle should these payments go to?", CYCLES, index=None, placeholder="Pick a cycle…",
                                format_func=label, key="c_hist")
            hdate = st.date_input("Actual paid date (optional)", value=None, key="d_hist")
            if hf:
                try:
                    items = c.read_paid_history(save_upload(hf))
                except ValueError as e:
                    items = []
                    st.error(str(e))
                if items:
                    pv = c.preview_import(conn, items)
                    prev = pd.DataFrame([{"Job": x["job_no"], "Name in file": x["label"],
                                          "Prepaid (Paid Portion)": x["paid_portion"], "Inferred rate": x["rate"],
                                          "Final (auto)": x["final"], "In Jobsites": x["in_jobsites"],
                                          "Has Prepaid": x["has_prepaid"], "Has Final": x["has_final"]} for x in pv])
                    st.dataframe(prev, hide_index=True, width="stretch")
                    st.caption(f"{len(pv)} jobs · total Prepaid {prev['Prepaid (Paid Portion)'].sum():,.2f} · "
                               f"total auto Final {prev['Final (auto)'].sum():,.2f} · "
                               f"{int(prev['Final (auto)'].isna().sum())} jobs without a Final yet (missing Jobsites) · "
                               f"{int((prev['Inferred rate'].fillna(0.1).round(3) != 0.1).sum())} jobs with a rate other than 10% · "
                               f"{int(prev['Has Prepaid'].sum())} jobs already have Prepaid (skipped)")
                    if st.button("Write to history", disabled=not hcyc, key="b_hist"):
                        res = c.import_paid_history(conn, items, hcyc, hf.name, hdate)
                        st.session_state["flash"] = [f"Recorded {len(res['recorded'])} payments, skipped {len(res['skipped'])}, "
                                                     f"{len(res['final_pending'])} jobs still without Final (missing Jobsites)."]
                        st.rerun()
            _n = c.imported_count(conn)
            if _n:
                st.divider()
                st.caption(f"{_n} payments in the history were created by the Excel import.")
                if st.checkbox("I want to delete the imported payments so I can import again (the app backs up first)", key="ck_undo") \
                        and st.button("Delete imported payments", key="b_undo"):
                    res = c.remove_imported(conn)
                    st.session_state["flash"] = [f"Deleted {res['removed']} payments. Backup: {res['backup']}"]
                    st.rerun()
    with t_ov:
        _h1, _h2 = st.columns([1, 1])
        cyc = _h1.selectbox("Filter by cycle", [None] + CYCLES, format_func=lambda x: "(All)" if x is None else label(x))
        who = _h2.multiselect("Salesperson", sales, placeholder="All salespersons", key="who_hist")
        p = c.payouts_for(conn, cyc, who)

        def hist_frame(items, cols):
            rows = []
            for x in items:
                f = c.flatten_detail(x)
                rows.append({"Cycle": label(x["cycle"]), "Paid date": x.get("paid_date"), "Type": {"PREPAID_50": "Prepaid 50%", "FINAL": "Final",
                                                                 "ADJUST": "CO adjustment"}[x["kind"]],
                             "Job": x["job_no"], "Customer": x["job_name"], "Sales": x["salesperson"],
                             "Original Contract": f["contract"], "Final Payment": f["final_payment"],
                             "Sales Tax": f["tax"], "Change Orders": f["change_orders"], "Net Contract": f["net"],
                             "Rate": f["rate"], "Total Commission": f["total_commission"], "Paid Portion": f["already_paid"],
                             "Card/Loan fee": f["fee"], "Paid": x["amount"], "Suggested": f["suggested"],
                             "Note": x["note"], "Job note": note_of(x["job_no"]), "Recorded at": x["created_at"]})
            return pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)

        def revert_box(items, ev, key):
            """Click a row in the table -> shows a button to revert that transaction."""
            sel = ev.selection.rows
            if not sel or sel[0] >= len(items):
                st.caption("Click a row to revert that transaction if it was confirmed by mistake.")
                return
            x = items[sel[0]]
            kind = {"PREPAID_50": "Prepaid 50%", "FINAL": "Final", "ADJUST": "CO adjustment"}[x["kind"]]
            st.warning(f"Selected: job {x['job_no']} · {kind} · {x['amount']:,.2f} · {label(x['cycle'])} · paid {x.get('paid_date') or '—'}")
            why = st.text_input("Reason for reverting (optional)", key=f"why_{key}")
            ok = st.checkbox("I want to cancel this transaction (a trace is kept, it can be recorded again)", key=f"ck_rv_{key}_{x['id']}")
            if st.button("Revert this transaction", disabled=not ok, key=f"b_rv_{key}_{x['id']}"):
                try:
                    r = c.revert_payout(conn, x["id"], why)
                    st.session_state["flash"] = [f"Reverted {r['kind']} of job {r['job_no']} ({r['amount']:,.2f}). The job is back in the waiting lists."]
                except ValueError as e:
                    st.session_state["flash"] = [str(e)]
                st.session_state["hist_ver"] = st.session_state.get("hist_ver", 0) + 1     # clear the old row selection
                st.rerun()

        with st.expander(f"Move payments to another pay cycle ({len(p)} shown by the filters above)"):
            if not p:
                st.caption("Nothing to move with the current filters.")
            else:
                st.caption("For payments recorded in the wrong cycle. Narrow the list with 'Filter by cycle' and the salesperson filter, tick the payments, "
                           "choose the new cycle and move them. Amounts do not change; every move is kept as a trace.")
                allsel = st.checkbox("Select all shown", key="mv_all")
                tbl = pd.DataFrame([{"Move": allsel, "Cycle": label(x["cycle"]), "Type": {"PREPAID_50": "Prepaid 50%", "FINAL": "Final", "ADJUST": "CO adjustment"}[x["kind"]],
                                     "Job": x["job_no"], "Customer": x["job_name"], "Sales": x["salesperson"], "Paid": x["amount"]} for x in p])
                ed_mv = st.data_editor(tbl, hide_index=True, width="stretch", key=f"mv_tbl_{allsel}_{cyc}_{len(p)}",
                                       disabled=[k for k in tbl.columns if k != "Move"],
                                       column_config={"Paid": st.column_config.NumberColumn(format="%.2f")})
                ids = [x["id"] for x, m in zip(p, ed_mv["Move"]) if m]
                cur_c = c.cycle_of(now)
                tgt = st.selectbox("Move the ticked payments to this cycle", CYCLES, index=CYCLES.index(cur_c) if cur_c in CYCLES else 0,
                                   format_func=label, key="mv_target")
                sure = st.checkbox(f"Yes, move {len(ids)} payments to {label(tgt)}", key=f"mv_ok_{len(ids)}_{tgt}", disabled=not ids)
                if st.button(f"Move {len(ids)} payments", type="primary", disabled=not (ids and sure), key="mv_btn"):
                    n_mv = c.move_payouts(conn, ids, tgt)
                    st.session_state["flash"] = [f"Moved {n_mv} payments to {label(tgt)}."]
                    st.rerun()
        pre = [x for x in p if x["kind"] == c.PREPAID]
        fin = [x for x in p if x["kind"] in (c.FINAL, c.ADJUST)]
        st.subheader(f"1) Prepaid 50% ({len(pre)} jobs)")
        st.metric("Total Prepaid paid", f"{sum(x['amount'] for x in pre):,.2f}")
        ev_pre = st.dataframe(hist_frame(pre, ["Paid date", "Cycle", "Job", "Customer", "Sales", "Original Contract", "Rate", "Paid",
                                               "Suggested", "Note", "Job note", "Recorded at"]), hide_index=True, width="stretch",
                              on_select="rerun", selection_mode="single-row", key=f"hist_sel_pre_{st.session_state.get('hist_ver', 0)}")
        revert_box(pre, ev_pre, "pre")
        st.subheader(f"2) Final ({len(fin)} payments)")
        st.metric("Total Final paid (incl. adjustments)", f"{sum(x['amount'] for x in fin):,.2f}")
        ev_fin = st.dataframe(hist_frame(fin, ["Paid date", "Cycle", "Type", "Job", "Customer", "Sales", "Final Payment", "Sales Tax",
                                               "Change Orders", "Net Contract", "Rate", "Total Commission", "Paid Portion",
                                               "Card/Loan fee", "Paid", "Suggested", "Note", "Job note", "Recorded at"]),
                              hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row", key=f"hist_sel_fin_{st.session_state.get('hist_ver', 0)}")
        revert_box(fin, ev_fin, "fin")
        _rv = c.reverted_list(conn)
        if _rv:
            with st.expander(f"Reverted transactions ({len(_rv)})"):
                st.dataframe(pd.DataFrame([{"Reverted at": x["reverted_at"], "Job": x["job_no"], "Customer": x["job_name"],
                                            "Type": x["kind"], "Amount": x["amount"], "Cycle": label(x["cycle"]),
                                            "Paid date": x["paid_date"], "Reason": x["reason"], "Note": x["note"]} for x in _rv]),
                             hide_index=True, width="stretch")
        st.subheader("3) Total to pay per salesperson in a cycle")
        _def = cyc or c.latest_cycle(conn) or c.cycle_of(now)
        tc = st.selectbox("Cycle", CYCLES, index=CYCLES.index(_def) if _def in CYCLES else 0, format_func=label, key="tot_cycle")
        _pp = c.payouts_for(conn, tc)
        if not _pp:
            st.caption(f"No payments recorded in {label(tc)}.")
        else:
            agg = {}
            for x in _pp:
                r_ = agg.setdefault(x["salesperson"] or "(no salesperson)", {"Prepaid 50%": 0.0, "Final": 0.0, "CO adjustment": 0.0, "Jobs": set()})
                r_[{"PREPAID_50": "Prepaid 50%", "FINAL": "Final", "ADJUST": "CO adjustment"}[x["kind"]]] += x["amount"]
                r_["Jobs"].add(x["job_no"])
            tdf = pd.DataFrame([{"Salesperson": k, "Jobs": len(v["Jobs"]), "Prepaid 50%": v["Prepaid 50%"], "Final": v["Final"],
                                 "CO adjustment": v["CO adjustment"], "Total to pay": v["Prepaid 50%"] + v["Final"] + v["CO adjustment"]}
                                for k, v in sorted(agg.items())])
            tdf.loc[len(tdf)] = ["All", len({x["job_no"] for x in _pp}), tdf["Prepaid 50%"].sum(), tdf["Final"].sum(),
                                 tdf["CO adjustment"].sum(), tdf["Total to pay"].sum()]
            st.dataframe(tdf, hide_index=True, width="stretch",
                         column_config={k: st.column_config.NumberColumn(format="%.2f") for k in ["Prepaid 50%", "Final", "CO adjustment", "Total to pay"]})
            from commission.exporter import build_totals_workbook
            tname = f"Total_to_pay_{tc}.xlsx"
            tdata = build_totals_workbook(tc, list(tdf.columns), tdf.round(2).values.tolist())

            def _save_totals(name=tname, data=tdata):
                if not USE_API:
                    return
                try:
                    how = boxapi.save_export(boxapi.TOTALS_URL, name, data)
                    st.session_state["totals_msg"] = (True, f"{name} {how} in the Box folder.")
                except boxapi.BoxError as e:
                    st.session_state["totals_msg"] = (False, f"{name} was NOT saved to Box: {e}")

            x1, x2 = st.columns(2)
            x1.download_button("Export to Excel and save to Box" if USE_API else "Export to Excel", data=tdata, file_name=tname,
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               key=f"tot_exp_{tc}", on_click=_save_totals, width="stretch", type="primary")
            if USE_API:
                x2.link_button("Open the Box folder", boxapi.TOTALS_URL, width="stretch")
            _msg = st.session_state.pop("totals_msg", None)
            if _msg:
                (st.success if _msg[0] else st.error)(_msg[1])
            st.caption(f"Everything recorded in {label(tc)}: prepaid 50% + final + CO adjustments (adjustments can be negative).")
        st.caption(f"Stored separately at: {Path(data_dir) / 'payout_history.db'} (readable copy: payout_history.csv; reverted transactions: payout_reverted.csv)")


# ---------- Excluded jobs: multi-select, saved in settings
if page == "Excluded jobs":
    jobs = by_saler(_all)
    opts = {r["job_no"]: f"{r['job_no']} · {r['job_name']} · {r['salesperson'] or '?'}" for r in jobs}
    chosen = st.multiselect("Excluded jobs (hidden from every table, remembered next time)", list(opts), format_func=opts.get,
                            default=[j for j in S["excluded_jobs"] if j in opts])
    # keep excluded jobs that are currently hidden by the salesperson filter
    persist(excluded_jobs=sorted((EXC - set(opts)) | set(chosen)))
    st.caption(f"{len(S['excluded_jobs'])} jobs excluded. The payment history is always shown.")

if page == "All jobs":
    _jw = c.jobs_without_contract(conn)
    if _jw:
        with st.expander(f"Jobs without a Contract Price ({len(_jw)})"):
            st.dataframe(pd.DataFrame(_jw).rename(columns={"job_no": "Job", "job_name": "Job name", "salesperson": "Salesperson",
                                                           "received": "Payments Received", "reason": "Reason"}),
                         hide_index=True, width="stretch")
    allj = by_saler(_all)
    if allj:
        df = pd.DataFrame(allj)[["job_no", "job_name", "salesperson", "pct", "state", "prepaid_amount",
                                 "prepaid_cycle", "final_amount", "final_cycle", "rate", "excluded"]]
        ed = st.data_editor(df, hide_index=True, key="all", width="stretch",
                            disabled=[x for x in df.columns if x != "rate"])
        if st.button("Save rates"):
            for _, r in ed.iterrows():
                c.set_rate(conn, r["job_no"], float(r["rate"]))
            st.session_state["flash"] = ["Rates saved"]
            st.rerun()
    else:
        st.info("No data yet — upload Jobsites.xlsx.")

# ---------- end of every run: write any history change made in this run to the shared folder
_hist_sync()
if USE_API and boxapi.IN_BROWSER:                                   # web page: no background thread, so send the changes of this run to Box now
    boxapi.push_now(CACHE, SETFILE)
    if boxapi.BG.error:
        st.warning(f"Changes could not be sent to Box yet: {boxapi.BG.error}")
