"""PREVIEW of the new design (reads Box, never writes to it). Original: ../app.py
Local UI:  streamlit run app.py   (no sample data, only the files you upload)"""
import html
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
PREVIEW = boxapi.READ_ONLY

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
               + ("(Preview: Box is read only here.) " if PREVIEW else "and sends every change back to Box within seconds. ") + "The Client Secret and sign-in stay only on this computer.")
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




def pay_list_block_or_ready(r, kind):
    """May this job be paid as `kind`: added by hand (above 40%) or already at the normal level."""
    if pay_list_block(r, kind) is None:
        return True
    if r["excluded"] or (kind == c.PREPAID and r["prepaid_amount"] is not None):
        return False
    return r["state"] in (("READY_50", "MISSED_50", "READY_FINAL") if kind == c.PREPAID else ("READY_FINAL",))

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# ---------- header: title · sections · search · settings
st.markdown("""<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&display=swap');
html, body, .stApp, button, input, textarea {font-family: 'IBM Plex Sans', sans-serif; font-variant-numeric: tabular-nums;}
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="collapsedControl"], [data-testid="stHeader"], [data-testid="stToolbar"] {display:none;}
.block-container {padding: .8rem 2.5rem 3rem; max-width: 100%;}
h1, h2, h3 {letter-spacing: -0.3px;}
.st-key-hdr {border-bottom: 1px solid #e6e9ee; padding-bottom: .6rem;}
div[class*="st-key-row_"] {border-bottom: 1px solid #eef0f3; padding: .35rem 0;}
.sub {color:#566273; font-size: .82rem; line-height: 1.35;}
.warn {color:#8a4a0c; font-size: .82rem;}
.num {text-align:right;}
.hd {color:#566273; font-size:.82rem;}
.bar {position:relative; width:100%; max-width:180px; height:6px; background:#e3e7ed; border-radius:3px; margin-top:.3rem;}
.bar b {display:block; height:6px; background:#1f3a5f; border-radius:3px;}
.bar i {position:absolute; left:50%; top:-4px; width:2px; height:14px; background:#c96a12;}
.calc {background:#f4f6f9; border-radius:10px; padding:14px 18px;}
.calc div {display:flex; justify-content:space-between; padding:2px 0;}
.calc .tot {border-top:1px solid #d5dbe3; margin-top:6px; padding-top:8px; font-weight:600; font-size:1.25rem;}
.st-key-paybar {background:#17202b; border-radius:12px; padding:.8rem 1.4rem; position:sticky; bottom:12px; z-index:5;}
.st-key-paybar p {color:#fff; margin:0;}
.st-key-paybar button {background:#fff;}
.st-key-paybar button p {color:#17202b; font-weight:600;}
/* two-line rows */
div[class*="st-key-row_"], div[class*="st-key-row_"] [data-testid="stVerticalBlock"] {gap:0;}
div[class*="st-key-row_"] [data-testid="stMarkdownContainer"], div[class*="st-key-row_"] p {margin-bottom:0;}
div[class*="st-key-row_"] button[kind="tertiary"] {min-height:0; padding:0; font-weight:500;}
.st-key-paybar .total {color:#fff; font-size:1.5rem; font-weight:600;}
</style>""", unsafe_allow_html=True)
if PREVIEW:
    st.info("PREVIEW of the new design. It reads your Box data but never writes to Box: history, notes, settings and Excel files changed here stay in this browser only.")

PAGES = ["Pay", "History", "Jobs"]
STATUS = {"Any status": None, "Under 50%": "WAITING", "~50% reached": "READY_50", "Past 50%, unpaid": "MISSED_50",
          "50% paid, waiting for 100%": "PREPAID", "100% reached, Final due": "READY_FINAL", "Fully paid": "FINAL_PAID", "No Contract Price": "NO_INVOICE"}
esc = lambda v: html.escape(str(v if v not in (None, "") else "—"))
money = lambda v: "—" if v is None else f"{v:,.2f}"
text = lambda body, cls="": st.markdown(f'<div class="{cls}">{body}</div>', unsafe_allow_html=True)


def clear_search():
    st.session_state["q"] = ""
    st.session_state["status_f"] = "Any status"


with st.container(key="hdr"):
    h1, h2, h3, h4, h5 = st.columns([1.9, 2.6, 3.2, 1.8, 0.6], vertical_alignment="center")
    h1.markdown("**Commission Tracker**")
    page = h2.segmented_control("Section", PAGES, default="Pay", key="page", label_visibility="collapsed", on_change=clear_search) or "Pay"
    search_q = h3.text_input("Search job", placeholder="Search job, customer, salesperson, change order", label_visibility="collapsed",
                             icon=":material/search:", key="q")
    status_f = h4.selectbox("Status", list(STATUS), label_visibility="collapsed", key="status_f")
    open_settings = h5.button("", icon=":material/tune:", help="Settings", key="btn_settings", width="stretch")

_errs = {**_sync["errors"], **st.session_state.get("sync_err", {})}
_hs_now = st.session_state.get("hist_status") or {}
if _errs or _hs_now.get("status") == "error":
    with st.container(border=True):
        for _m in list(_errs.values()) + ([_hs_now["msg"]] if _hs_now.get("status") == "error" else []):
            st.warning(_m)
        e1, e2 = st.columns([1, 4])
        e1.link_button("Open Box in the browser", boxapi.load()["urls"]["data"])
        if e2.button("Try again", key="err_retry"):
            st.session_state.pop("sync_err", None)
            persist(sigs=c.sync_sources(conn, S, force=False)["sigs"])
            st.rerun()

sales = sorted({r["salesperson"] for r in conn.execute("SELECT salesperson FROM jobs") if r["salesperson"]})
INV_CYCLES = c.invoice_cycles(conn)
_opts = ["ALL"] + INV_CYCLES
_want_c = S.get("invoice_cycle", "AUTO")
who = [s for s in S["salespersons"] if s in sales]
inv_cycle = _want_c if _want_c in _opts else (INV_CYCLES[0] if INV_CYCLES else "ALL")
use_filter = bool(S["use_job_filter"])
searching = bool(search_q.strip() or STATUS[status_f])

if page == "Pay" and not searching:
    f1, f2, f3, f4 = st.columns([3.4, 2.4, 2, 1.3], vertical_alignment="center")
    f1.markdown("## Ready to pay")
    who = f2.multiselect("Salesperson", sales, default=who, placeholder="All salespeople", label_visibility="collapsed", key="who")
    inv_cycle = f3.selectbox("Invoice pay cycle", _opts, index=_opts.index(inv_cycle), label_visibility="collapsed", key="inv_cycle_sel",
                             format_func=lambda x: "All pay dates" if x == "ALL" else f"Paid {c.cycle_label(x)}")
    use_filter = f4.toggle("Invoice filter", value=use_filter, help="Only the jobs of the invoice file (inside the chosen pay cycle).")
    persist(salespersons=who, use_job_filter=use_filter, **({"invoice_cycle": inv_cycle} if INV_CYCLES else {}))
    if "jf" in (S.get("sigs") or {}) and not INV_CYCLES:
        st.warning("The invoice file is loaded but no payment dates were read from it (columns Job, Date paid, Payment amount).")

tol, final_min = float(S["tol"]), float(S["final_min"])
FILT = c.invoice_jobs(conn, None if inv_cycle == "ALL" else inv_cycle) if use_filter else None
PAID_IN = c.invoice_paid_in_cycle(conn, inv_cycle) if (use_filter and inv_cycle != "ALL" and INV_CYCLES) else {}
EXC = set(S["excluded_jobs"])


def overview():
    return c.job_overview(conn, tol, final_min, None, EXC, include_excluded=True, overrides=S.get("overrides") or {})


_all = overview()
BY_NO = {r["job_no"]: r for r in _all}
_want = {c.norm(x) for x in who}
by_saler = lambda rows: [r for r in rows if not _want or c.norm(r["salesperson"]) in _want]


# ---------- waiting list: selecting a job = adding it
AMOUNTS = st.session_state.setdefault("amounts", {})          # hand-typed amounts {"job|kind": value}


def ready(r, kind):
    """The row with the numbers needed to pay it as `kind` (same formulas as core)."""
    if kind == c.PREPAID:
        sg = r.get("prepay_suggested")
        if sg is None:
            sg = c.prepay_amount(r["contract"], r["rate"])
        return {**r, "suggested": sg}
    calc = r["calc"] or c.final_calc(r["received"], r["rate"], c.deducted_change_orders(conn, r["job_no"], r["salesperson"]), c.paid_total(conn, r["job_no"]))
    return {**r, "calc": calc, "suggested": calc["balance"]}


def stage(jn, kind):
    r = ready(BY_NO[jn], kind)
    key = f"{jn}|{kind}"
    sug = r["suggested"]
    amt = AMOUNTS.get(key, sug)
    base = {"name": r["job_name"], "saler": r["salesperson"], "job": jn, "kind": kind, "amount": float(amt), "suggested": float(sug),
            "note": "; ".join(x for x in ("manually adjusted" if abs(amt - sug) > 0.005 else "", c.manual_note(r["manual"]),
                                          early_reason(r, kind, final_min, tol)) if x),
            "label": KIND_NAME[kind]}
    if kind == c.PREPAID:
        base["detail"] = {"contract": r["contract"], "rate": r["rate"], "pct": r["pct"], "suggested": sug}
    else:
        vals = {k: r["calc"][k] for k in FIN_MAP.values()}
        vals["balance"] = amt
        base["detail"] = {**vals, "contract": r["contract"], "suggested": sug}
    STAGED[key] = base


def unstage(jn, kind):
    STAGED.pop(f"{jn}|{kind}", None)
    AMOUNTS.pop(f"{jn}|{kind}", None)


def toggle_stage(jn, kind, wkey):
    stage(jn, kind) if st.session_state[wkey] else unstage(jn, kind)


def add_job(jn, kind):
    """Button: add by hand (above 40% paid). It stays in the list even when the filters would hide it."""
    PINNED.add((jn, kind))
    stage(jn, kind)


if "_stage_after" in st.session_state:                           # asked from the job drawer, done with the recalculated numbers
    _j, _k = st.session_state.pop("_stage_after")
    PINNED.add((_j, _k))
    STAGED[f"{_j}|{_k}"] = {}
for _key in list(STAGED):                                        # waiting amounts always follow the current numbers
    _j, _k = _key.split("|", 1)
    if _j in BY_NO and pay_list_block_or_ready(BY_NO[_j], _k):
        stage(_j, _k)
    else:
        STAGED.pop(_key)


# ---------- job drawer
def open_job(jn, kind=None):
    for k in list(st.session_state):
        if str(k).startswith("jd_"):
            del st.session_state[k]
    st.session_state["_open_job"] = (jn, kind)


@st.dialog("Job detail", width="large", on_dismiss="rerun")
def job_dialog(jn, kind):
    r, info = BY_NO.get(jn), c.job_info(conn, jn)
    if not r or not info:
        st.warning("No data found for this job.")
        return
    st.markdown(f"### {r['job_name'] or jn}")
    text(f"{esc(jn)} · {esc(r['salesperson'])} · PM {esc(info['project_manager'])} · {esc(info['status'])} · created {esc(info['created_date'])}", "sub")

    kinds = [k for k in (c.PREPAID, c.FINAL) if pay_list_block_or_ready(r, k)]
    if kind not in kinds:
        kind = (c.FINAL if r["state"] == "READY_FINAL" and c.FINAL in kinds else kinds[0]) if kinds else None
    if len(kinds) > 1:
        kind = st.radio("Pay as", kinds, index=kinds.index(kind), format_func=KIND_NAME.get, horizontal=True, key="jd_kind")

    st.markdown("**Numbers**")
    n1, n2, n3 = st.columns([2, 2, 1.3])
    contract = n1.number_input("Contract Price", value=None if r["contract"] is None else float(r["contract"]), step=100.0, format="%.2f", key="jd_con")
    received = n2.number_input("Received", value=None if r["received"] is None else float(r["received"]), step=100.0, format="%.2f", key="jd_rec")
    rate = n3.number_input("Rate (%)", value=float(r["rate"]) * 100, step=0.5, format="%.2f", key="jd_rate") / 100
    if r["manual"]:
        text(esc(c.manual_note(r["manual"])) + ". Noted on the payment in History.", "warn")
        if st.button("Reset to file values", key="jd_reset"):
            reset_manual(jn)
            open_job(jn, kind)
            st.rerun()

    st.markdown("**Change orders**")
    det = c.change_order_detail(conn, jn, r["salesperson"])
    ignored = c.co_ignored(conn, jn, r["salesperson"])
    ticks, co_sum = {}, 0.0
    if not det:
        st.caption("This job has no change orders.")
    for i, x in enumerate(det):
        a, b = st.columns([5, 1.3], vertical_alignment="center")
        on = a.checkbox(f"CO {x['co_id']} · {x['title'] or ''}", value=bool(x["deduct"]), disabled=not x["eligible"], key=f"jd_co_{i}")
        text(f"{esc(x['status'])} · by {esc(x['created_by'])} · {esc(x['treatment'])}", "sub")
        b.markdown(f'<div class="num">{money(x["total_price"])}</div>', unsafe_allow_html=True)
        if x["eligible"]:
            ticks[x["co_id"]] = (bool(x["deduct"]), on)
            co_sum += (x["total_price"] or 0.0) if on else 0.0
    always = st.checkbox("Always remove change orders for this job and salesperson", value=ignored, key="jd_ign") if det else ignored
    if always:
        co_sum = 0.0
    if ignored and not always:
        st.caption("Press Save to bring the change orders back into the calculation.")

    paid = c.paid_total(conn, jn)
    sug = None
    if kind == c.FINAL and received is not None:
        k = c.final_calc(received, rate, co_sum, paid)
        sug = k["balance"]
        lines = [("Final Payment (received)", money(k["final_payment"])), (f"Sales Tax ({c.TAX_RATE:.0%})", "− " + money(k["tax"])),
                 ("Change Orders", "− " + money(k["change_orders"])), ("Net Contract", money(k["net"])), ("Rate", f"{rate:.2%}"),
                 ("Total Commission", money(k["total_commission"])), ("Paid Portion", "− " + money(k["already_paid"]))]
    elif kind == c.PREPAID and contract is not None:
        sug = c.prepay_amount(contract, rate)
        lines = [("Contract Price", money(contract)), ("Rate", f"{rate:.2%}"), ("50% of the commission", money(sug))]
    if sug is not None:
        text("".join(f"<div><span>{a}</span><span>{b}</span></div>" for a, b in lines)
             + f'<div class="tot"><span>Suggested to pay</span><span>{money(sug)}</span></div>', "calc")
        key = f"{jn}|{kind}"
        other = st.checkbox("Pay a different amount", value=key in AMOUNTS, key=f"jd_other_{kind}")
        amount = st.number_input("Amount to pay", value=float(AMOUNTS.get(key, sug)), step=1.0, format="%.2f", key=f"jd_amt_{kind}") if other else None
    note = st.text_input("Note", value=note_of(jn), key="jd_note")

    def save():
        o_rate = (r["manual"].get("rate") or {}).get("orig", r["rate"])
        for fld, new, cur, orig in (("contract", contract, r["contract"], r.get("contract_file")),
                                    ("received", received, r["received"], r.get("received_file")), ("rate", rate, r["rate"], o_rate)):
            if new is not None and (cur is None or abs(new - cur) > 1e-9):
                save_manual(jn, fld, new, orig)
        for co_id, (was, now_) in ticks.items():
            if was != now_:
                c.set_co_skip(conn, jn, co_id, not now_)
        if always != ignored:
            c.set_co_ignore(conn, jn, r["salesperson"], always)
        if note != note_of(jn):
            c.set_note(data_dir, S, jn, note)

    b1, b2 = st.columns(2)
    if sug is not None and b1.button(f"Save and add to {KIND_NAME[kind]} pay", type="primary", key="jd_add", width="stretch"):
        save()
        if amount is None:
            AMOUNTS.pop(f"{jn}|{kind}", None)
        else:
            AMOUNTS[f"{jn}|{kind}"] = amount
        st.session_state["_stage_after"] = (jn, kind)
        st.session_state["flash"] = [f"Job {jn} added to the {KIND_NAME[kind]} payments."]
        st.rerun()
    if b2.button("Save only", key="jd_save", width="stretch"):
        save()
        st.session_state["flash"] = [f"Job {jn} saved."]
        st.rerun()
    for k_ in (c.PREPAID, c.FINAL):
        why = pay_list_block(r, k_)
        if why and k_ not in kinds:
            st.caption(f"{KIND_NAME[k_]}: {why}.")
    with st.expander("Invoices (view only)"):
        invoice_table(jn)
    with st.expander("Payment history"):
        if info["payouts"]:
            st.dataframe(pd.DataFrame([{"Type": x["kind"], "Amount": x["amount"], "Paid date": x["paid_date"] or "—", "Cycle": label(x["cycle"]),
                                        "Note": x["note"]} for x in info["payouts"]]), hide_index=True, width="stretch")
        else:
            st.caption("Nothing paid yet.")


# ---------- review drawer
@st.dialog("Review payments", width="large", on_dismiss="rerun")
def review_dialog():
    if not STAGED:
        st.info("Nothing is waiting for review.")
        return
    for key, v in list(STAGED.items()):
        a, b, d = st.columns([4, 1.5, 1], vertical_alignment="center")
        with a:
            text(f"<b>{esc(v['name'])}</b>", "")
            text(f"{esc(v['job'])} · {esc(v['saler'])}, {v['label']} payment" + (f" · {esc(v['note'])}" if v["note"] else ""), "sub")
            if v["kind"] == c.FINAL:
                k = v["detail"]
                text(f"Received {money(k['final_payment'])} − tax {money(k['tax'])} − change orders {money(k['change_orders'])} = {money(k['net'])}; "
                     f"× {k['rate']:.0%} = {money(k['total_commission'])}, less {money(k['already_paid'])} paid", "sub")
        b.markdown(f'<div class="num"><b>{money(v["amount"])}</b></div>', unsafe_allow_html=True)
        if d.button("Remove", key=f"rv_rm_{key}", type="tertiary"):
            unstage(v["job"], v["kind"])
            st.rerun(scope="fragment")
    by = {}
    for v in STAGED.values():
        by[v["saler"] or "(no salesperson)"] = by.get(v["saler"] or "(no salesperson)", 0.0) + v["amount"]
    text("".join(f"<div><span>{esc(k)}</span><span>{money(a)}</span></div>" for k, a in sorted(by.items()))
         + f'<div class="tot"><span>Total ({len(STAGED)})</span><span>{money(sum(by.values()))}</span></div>', "calc")
    rec_cycle, paid_date = pay_target("rv")
    both = sorted({v["job"] for v in STAGED.values() if v["kind"] == c.PREPAID and f"{v['job']}|{c.FINAL}" in STAGED})
    if both:
        st.error("These jobs are selected for BOTH 50% and Final: " + ", ".join(both) + ". Paying both would pay the commission twice. Remove one of them.")
    sure = st.checkbox("I have checked these payments", key=f"cf_sure_{len(STAGED)}")
    a, b = st.columns([3, 1])
    if a.button("Move to history (paid)", type="primary", disabled=not sure or bool(both), key="cf_ok", width="stretch"):
        msgs = []
        for key, v in sorted(STAGED.items(), key=lambda kv: kv[1]["label"] != "50%"):          # 50% before Final
            try:
                c.record_payout(conn, v["job"], v["kind"], float(v["amount"]), rec_cycle, v["note"], v["detail"], paid_date=paid_date)
                msgs.append(f"{v['job']} ({v['label']}): recorded {float(v['amount']):,.2f}")
                unstage(v["job"], v["kind"])
                PINNED.discard((v["job"], v["kind"]))
            except ValueError as e:
                msgs.append(str(e))
        st.session_state["flash"] = msgs
        st.rerun()
    if b.button("Clear all", key="cf_clear", width="stretch"):
        for v in list(STAGED.values()):
            unstage(v["job"], v["kind"])
        st.rerun()


# ---------- Pay page
def job_cell(col, r, kind, extra=""):
    col.button(r["job_name"] or r["job_no"], key=f"open_{kind}_{r['job_no']}", type="tertiary", on_click=open_job, args=(r["job_no"], kind))
    bits = [r["job_no"], r["salesperson"], r.get("status"), extra, note_of(r["job_no"])]
    col.markdown(f'<div class="sub">{" · ".join(esc(x) for x in bits if x)}</div>', unsafe_allow_html=True)


def progress(col, r):
    pct = r["pct"]
    if pct is None:
        col.markdown("—")
        return
    col.markdown(f'<div class="bar"><b style="width:{max(0, min(pct, 1)) * 100:.0f}%"></b><i></i></div>'
                 f'<div class="sub">{pct:.1%} · {money(r["received"])}</div>', unsafe_allow_html=True)


def header(widths, names, right=()):
    for i, (col, n) in enumerate(zip(st.columns(widths), names)):
        col.markdown(f'<div class="hd {"num" if i in right else ""}">{n}</div>', unsafe_allow_html=True)


def paged(rows, key, size=25):
    if len(rows) <= size:
        return rows
    n = (len(rows) - 1) // size + 1
    p = st.number_input(f"Page (of {n}, {len(rows)} jobs)", 1, n, 1, key=f"pg_{key}")
    return rows[(p - 1) * size:p * size]


def select_box(col, r, kind):
    wkey = f"sel_{kind}_{r['job_no']}"
    st.session_state[wkey] = f"{r['job_no']}|{kind}" in STAGED
    col.checkbox(f"Select job {r['job_no']}", key=wkey, label_visibility="collapsed", on_change=toggle_stage, args=(r["job_no"], kind, wkey))


def select_all(rows, kind):
    a, b, _ = st.columns([1.1, 1.4, 7])
    a.button("Select all", key=f"all_{kind}", on_click=lambda: [stage(r["job_no"], kind) for r in rows])
    b.button("Clear selection", key=f"none_{kind}", on_click=lambda: [unstage(r["job_no"], kind) for r in rows])


def pay_lists():
    rows = by_saler([r for r in _all if not r["excluded"]])
    if FILT is not None:
        rows = [r for r in rows if r["job_no"] in FILT]
    under = [r for r in rows if r["state"] == "WAITING"]
    half = [r for r in rows if r["state"] in ("READY_50", "MISSED_50") or (r["state"] == "READY_FINAL" and r["prepaid_amount"] is None)]
    fin = [r for r in rows if r["state"] == "READY_FINAL"]
    for lst, kind in ((half, c.PREPAID), (fin, c.FINAL)):          # jobs added by hand
        have = {r["job_no"] for r in lst}
        lst += [r for r in _all if (r["job_no"], kind) in PINNED and r["job_no"] not in have and pay_list_block(r, kind) is None]
    other = [r for r in rows if r["state"] in ("PREPAID", "FINAL_PAID", "NO_INVOICE")]
    return under, [ready(r, c.PREPAID) for r in half], [ready(r, c.FINAL) for r in fin], other


def pay_page():
    under, half, fin, other = pay_lists()
    adj = c.adjustments(conn, who, EXC)
    names = {"half": f"50% payment ({len(half)})", "fin": f"Final ({len(fin)})", "under": f"Under 50% ({len(under)})",
             "co": f"Change order updates ({len(adj)})", "other": f"Other ({len(other)})"}
    tab = st.segmented_control("List", list(names), default="half", format_func=names.get, key="tab", label_visibility="collapsed") or "half"
    if FILT is not None:
        miss = sorted(FILT - set(BY_NO))
        if miss:
            with st.expander(f"{len(miss)} jobs of the invoice file are not in Jobsites"):
                st.write(", ".join(miss))
    if tab == "half":
        if not half:
            st.info("No jobs waiting for a 50% payment.")
        else:
            select_all(half, c.PREPAID)
            w = [0.4, 3.4, 1.4, 2, 1.4]
            header(w, ["", "Job", "Contract", "Received", "To pay"], right=(2, 4))
            for r in paged(half, "half"):
                with st.container(key=f"row_h_{r['job_no']}"):
                    a, b, d, e, f = st.columns(w, vertical_alignment="center")
                    select_box(a, r, c.PREPAID)
                    job_cell(b, r, c.PREPAID, early_reason(r, c.PREPAID, final_min, tol) or (f"paid in cycle {money(PAID_IN.get(r['job_no']))}" if r["job_no"] in PAID_IN else ""))
                    d.markdown(f'<div class="num">{money(r["contract"])}</div>', unsafe_allow_html=True)
                    progress(e, r)
                    f.markdown(f'<div class="num"><b>{money(AMOUNTS.get(r["job_no"] + "|" + c.PREPAID, r["suggested"]))}</b></div>', unsafe_allow_html=True)
    elif tab == "fin":
        if not fin:
            st.info("No jobs waiting for a Final payment.")
        else:
            select_all(fin, c.FINAL)
            w = [0.4, 2.8, 1.2, 1, 1, 1.2, .7, 1.1, 1.1, 1.1]
            header(w, ["", "Job", "Final Payment", f"Sales Tax {c.TAX_RATE:.0%}", "Change Orders", "Net Contract", "Rate", "Total Commission",
                       "Paid Portion", "To pay"], right=range(2, 10))
            for r in paged(fin, "fin"):
                k = r["calc"]
                with st.container(key=f"row_f_{r['job_no']}"):
                    cols = st.columns(w, vertical_alignment="center")
                    select_box(cols[0], r, c.FINAL)
                    job_cell(cols[1], r, c.FINAL)
                    vals = [money(k["final_payment"]), money(k["tax"]), money(k["change_orders"]), money(k["net"]), f"{k['rate']:.0%}",
                            money(k["total_commission"]), money(k["already_paid"]),
                            f"<b>{money(AMOUNTS.get(r['job_no'] + '|' + c.FINAL, k['balance']))}</b>"]
                    for col, v in zip(cols[2:], vals):
                        col.markdown(f'<div class="num">{v}</div>', unsafe_allow_html=True)
    elif tab == "under":
        if not under:
            st.info("No jobs under 50%.")
        else:
            st.caption("Jobs above 40% paid can be added early.")
            under = sorted(under, key=lambda r: -(r["pct"] or 0))
            w = [3.4, 1.3, 2, 1.4, 1.2, 1.2]
            header(w, ["Job", "Contract", "Received", "Still needed for 50%", "", ""], right=(1, 3))
            for r in paged(under, "under"):
                with st.container(key=f"row_u_{r['job_no']}"):
                    a, b, d, e, f, g = st.columns(w, vertical_alignment="center")
                    job_cell(a, r, None)
                    b.markdown(f'<div class="num">{money(r["contract"])}</div>', unsafe_allow_html=True)
                    progress(d, r)
                    e.markdown(f'<div class="num">{money(max(0.0, r["contract"] * 0.5 - (r["received"] or 0.0)))}</div>', unsafe_allow_html=True)
                    for col, kind in ((f, c.PREPAID), (g, c.FINAL)):
                        if pay_list_block(r, kind) is None:
                            added = f"{r['job_no']}|{kind}" in STAGED
                            col.button("Added" if added else f"Add to {KIND_NAME[kind]}", key=f"add_{kind}_{r['job_no']}", disabled=added,
                                       on_click=add_job, args=(r["job_no"], kind), width="stretch")
    elif tab == "co":
        co_updates(adj)
    else:
        for r in paged(other, "other"):
            with st.container(key=f"row_o_{r['job_no']}"):
                a, b, d = st.columns([4, 2, 3], vertical_alignment="center")
                job_cell(a, r, None)
                progress(b, r)
                d.markdown(c.WHERE_TEXT[r["state"]])
    manual_edits_box()
    if STAGED:
        with st.container(key="paybar"):
            a, b, d = st.columns([5, 2, 1.6], vertical_alignment="center")
            n50 = sum(v["kind"] == c.PREPAID for v in STAGED.values())
            a.markdown(f"{len(STAGED)} {'job' if len(STAGED) == 1 else 'jobs'} selected ({n50} at 50%, {len(STAGED) - n50} final)")
            b.markdown(f'<div class="total">${sum(v["amount"] for v in STAGED.values()):,.2f}</div>', unsafe_allow_html=True)
            if d.button("Review payments", key="open_review", width="stretch"):
                review_dialog()


def co_updates(adj):
    if not adj:
        st.info("No adjustments: no Final payment has change orders that changed after it was paid.")
        return
    st.dataframe(pd.DataFrame([{"Job": x["job_no"], "Sales": x["salesperson"], "Final Payment": x["calc"]["final_payment"], "Sales Tax": x["calc"]["tax"],
                                "Previous deduct CO": x["prev_change_orders"], "Change Orders Net out": x["calc"]["change_orders"],
                                "Net Contract": x["calc"]["net"], "Rate": x["calc"]["rate"], "Total Commission": x["calc"]["total_commission"],
                                "Paid so far": x["calc"]["already_paid"], "Balance (+ pay more / − take back)": x["delta"]} for x in adj]),
                 hide_index=True, width="stretch")
    jn = st.selectbox("Job", [x["job_no"] for x in adj])
    d0 = next(x for x in adj if x["job_no"] == jn)
    co_table(jn, d0["salesperson"], "bd")
    rec_cycle, paid_date = pay_target("adj")
    amt = st.number_input("Adjustment amount (editable)", value=round(float(d0["delta"]), 2), step=1.0, format="%.2f")
    if st.button("Record adjustment", type="primary"):
        c.record_payout(conn, jn, c.ADJUST, amt, rec_cycle, "CO adjustment", {**d0["calc"], "suggested": d0["delta"]}, paid_date=paid_date)
        st.session_state["flash"] = [f"{jn}: recorded {amt:,.2f}"]
        st.rerun()


# ---------- search
def search_page():
    res = c.search_jobs(conn, search_q, tol, final_min, EXC, match_all=bool(STATUS[status_f]))
    if STATUS[status_f]:
        res = [r for r in res if r["state"] == STATUS[status_f]]
    a, b = st.columns([6, 1], vertical_alignment="center")
    a.markdown(f"## {len(res)} jobs found")
    b.button("Clear search", on_click=clear_search, key="clear_q")
    st.caption("Search looks at every job and ignores the salesperson and pay cycle filters.")
    by_cycle = {cy: c.invoice_paid_in_cycle(conn, cy) for cy in INV_CYCLES}
    paid_txt = lambda name, p: f"{name} paid: {p['amount']:,.2f} in {label(p['cycle'])}" if p else ""
    for s in res[:50]:
        r = BY_NO.get(s["job_no"])
        if not r:
            continue
        jn = r["job_no"]
        with st.container(key=f"row_s_{jn}"):
            x, y, z = st.columns([3, 4.5, 1.8], vertical_alignment="center")
            job_cell(x, r, None)
            det = c.change_order_detail(conn, jn, r["salesperson"])
            info = [p for p in (paid_txt("50%", s["prepaid"]), paid_txt("Final", s["final"])) if p] or ["Nothing paid yet"]
            info.append(f"{sum(d['deduct'] for d in det)} of {len(det)} change orders deducted" if det else "No change orders")
            pct = "" if r["pct"] is None else f", {r['pct']:.1%} paid"
            y.markdown(f"**{s['where']}{pct}**")
            y.markdown(f'<div class="sub">{esc(". ".join(info))}</div>', unsafe_allow_html=True)
            why = []
            if r["state"] in ("READY_50", "MISSED_50", "READY_FINAL") and not r["excluded"]:
                if _want and c.norm(r["salesperson"]) not in _want:
                    why.append("Salesperson filter")
                if FILT is not None and jn not in FILT:
                    why.append(cycle_reason(jn, inv_cycle, by_cycle))
            if why:
                y.markdown(f'<div class="warn">Not in the Pay list: {esc("; ".join(why))}</div>', unsafe_allow_html=True)
            can = [k for k in (c.PREPAID, c.FINAL) if not pay_list_block(r, k)]
            if any(early_reason(r, k, final_min, tol) for k in can):
                y.markdown('<div class="warn">Adding now pays early (the job is above 40%).</div>', unsafe_allow_html=True)
            for k in can:
                added = f"{jn}|{k}" in STAGED
                z.button(f"Added to {KIND_NAME[k]}" if added else f"Add to {KIND_NAME[k]} list", key=f"s_{k}_{jn}", disabled=added,
                         on_click=add_job, args=(jn, k), width="stretch")
            if not can:
                z.caption(pay_list_block(r, c.FINAL) or "No action")
    if len(res) > 50:
        st.caption(f"Showing the first 50 of {len(res)}; type something more specific.")
    if STAGED and st.button(f"Review {len(STAGED)} payments", type="primary", key="s_review"):
        review_dialog()


# ---------- History
KIND_TXT = {"PREPAID_50": "Prepaid 50%", "FINAL": "Final", "ADJUST": "CO adjustment"}


def hist_frame(items, cols):
    rows = []
    for x in items:
        f = c.flatten_detail(x)
        rows.append({"Cycle": label(x["cycle"]), "Paid date": x.get("paid_date"), "Type": KIND_TXT[x["kind"]], "Job": x["job_no"],
                     "Customer": x["job_name"], "Sales": x["salesperson"], "Original Contract": f["contract"], "Final Payment": f["final_payment"],
                     "Sales Tax": f["tax"], "Change Orders": f["change_orders"], "Net Contract": f["net"], "Rate": f["rate"],
                     "Total Commission": f["total_commission"], "Paid Portion": f["already_paid"], "Card/Loan fee": f["fee"], "Paid": x["amount"],
                     "Suggested": f["suggested"], "Note": x["note"], "Job note": note_of(x["job_no"]), "Recorded at": x["created_at"]})
    return pd.DataFrame(rows, columns=cols)


def history_page():
    a, b, d = st.columns([3, 2.4, 2.4], vertical_alignment="center")
    a.markdown("## History")
    cyc_opts = [None] + CYCLES
    latest = c.latest_cycle(conn)
    cyc = b.selectbox("Pay cycle", cyc_opts, index=cyc_opts.index(latest) if latest in cyc_opts else 0,
                      format_func=lambda x: "All cycles" if x is None else label(x), key="h_cycle", label_visibility="collapsed")
    wh = d.multiselect("Salesperson", sales, placeholder="All salespeople", key="who_hist", label_visibility="collapsed")
    p = c.payouts_for(conn, cyc, wh)

    pp = c.payouts_for(conn, cyc) if cyc else []
    e1, e2, _ = st.columns([2.2, 1.4, 4])
    if pp:
        agg = {}
        for x in pp:
            r_ = agg.setdefault(x["salesperson"] or "(no salesperson)", {"PREPAID_50": 0.0, "FINAL": 0.0, "ADJUST": 0.0, "Jobs": set()})
            r_[x["kind"]] += x["amount"]
            r_["Jobs"].add(x["job_no"])
        tdf = pd.DataFrame([{"Salesperson": k, "Jobs": len(v["Jobs"]), "Prepaid 50%": v["PREPAID_50"], "Final": v["FINAL"], "CO adjustment": v["ADJUST"],
                             "Total to pay": v["PREPAID_50"] + v["FINAL"] + v["ADJUST"]} for k, v in sorted(agg.items())])
        tdf.loc[len(tdf)] = ["All", len({x["job_no"] for x in pp}), tdf["Prepaid 50%"].sum(), tdf["Final"].sum(), tdf["CO adjustment"].sum(), tdf["Total to pay"].sum()]
        from commission.exporter import build_cycle_workbook, build_totals_workbook
        tname = f"Total_to_pay_{cyc}.xlsx"
        tdata = build_totals_workbook(cyc, list(tdf.columns), tdf.round(2).values.tolist())

        def save_totals(name=tname, data=tdata):
            if not USE_API:
                return
            if PREVIEW:
                st.session_state["totals_msg"] = (True, f"Preview: {name} was downloaded only, nothing saved to Box.")
                return
            try:
                st.session_state["totals_msg"] = (True, f"{name} {boxapi.save_export(boxapi.TOTALS_URL, name, data)} in the Box folder.")
            except boxapi.BoxError as ex:
                st.session_state["totals_msg"] = (False, f"{name} was NOT saved to Box: {ex}")

        e1.download_button("Export to Excel and save to Box" if USE_API and not PREVIEW else "Export to Excel", data=tdata, file_name=tname,
                           mime=XLSX, key=f"tot_exp_{cyc}", on_click=save_totals, type="primary", width="stretch")
    with e2.popover("More exports", width="stretch"):
        if pp:
            st.download_button("Statement per salesperson", data=build_cycle_workbook(conn, cyc), file_name=f"Commission_Statement_{cyc}.xlsx", mime=XLSX, key=f"exp_{cyc}")
        if USE_API:
            st.link_button("Open the Box folder", boxapi.TOTALS_URL)
        st.markdown("**Sales report**")
        ys = sorted({x["final_date"][:4] for x in c.sales_report_rows(conn, final_min) if x["final_date"]}, reverse=True)
        yr = st.selectbox("Year", ["All years"] + ys, key="sr_year")
        if st.button("Prepare sales report", key="srb"):
            from commission.exporter import build_sales_report
            st.session_state["sr_bytes"] = (yr, build_sales_report(conn, None if yr == "All years" else int(yr), final_min))
        sb = st.session_state.get("sr_bytes")
        if sb and sb[0] == yr:
            sname = f"Sales_Report_{'All_years' if yr == 'All years' else yr}.xlsx"

            def save_sales(name=sname, data=sb[1]):        # same name every time, so Box adds a new version
                if not USE_API:
                    return
                if PREVIEW:
                    st.session_state["totals_msg"] = (True, f"Preview: {name} was downloaded only, nothing saved to Box.")
                    return
                try:
                    st.session_state["totals_msg"] = (True, f"{name} {boxapi.save_export(boxapi.TOTALS_URL, name, data)} in the Box folder.")
                except boxapi.BoxError as ex:
                    st.session_state["totals_msg"] = (False, f"{name} was NOT saved to Box: {ex}")

            st.download_button("Download and save to Box" if USE_API and not PREVIEW else "Download sales report", data=sb[1], file_name=sname,
                               mime=XLSX, key="sr_dl", on_click=save_sales)
    msg = st.session_state.pop("totals_msg", None)
    if msg:
        (st.success if msg[0] else st.error)(msg[1])

    if pp:
        st.markdown("**Total per salesperson**")
        st.dataframe(tdf, hide_index=True, width="stretch",
                     column_config={k: st.column_config.NumberColumn(format="%.2f") for k in ["Prepaid 50%", "Final", "CO adjustment", "Total to pay"]})
    st.markdown(f"**Payments** ({len(p)}, total {sum(x['amount'] for x in p):,.2f})")
    if not p:
        st.caption("No payments recorded.")
    ver = st.session_state.get("hist_ver", 0)
    for x in paged(p, f"hist_{cyc}"):
        with st.container(key=f"row_p_{x['id']}"):
            a, b, d = st.columns([6, 1.5, 0.8], vertical_alignment="center")
            a.markdown(f"<b>{esc(x['job_name'])}</b>, {KIND_TXT[x['kind']]}<div class='sub'>{esc(x['job_no'])} · {esc(x['salesperson'])} · {esc(label(x['cycle']))} · paid {esc(x.get('paid_date'))}"
                       + (f" · {esc(x['note'])}" if x["note"] else "") + "</div>", unsafe_allow_html=True)
            b.markdown(f'<div class="num">{money(x["amount"])}</div>', unsafe_allow_html=True)
            with d.popover("", icon=":material/more_horiz:"):
                cur = c.cycle_of(now)
                tgt = st.selectbox("Move to cycle", CYCLES, index=CYCLES.index(cur) if cur in CYCLES else 0, format_func=label, key=f"mv_{x['id']}_{ver}")
                if st.button("Move", key=f"mvb_{x['id']}_{ver}"):
                    c.move_payouts(conn, [x["id"]], tgt)
                    st.session_state["flash"] = [f"Moved job {x['job_no']} to {label(tgt)}."]
                    st.session_state["hist_ver"] = ver + 1
                    st.rerun()
                st.divider()
                why = st.text_input("Reason for reverting (optional)", key=f"why_{x['id']}_{ver}")
                ok = st.checkbox("Cancel this transaction (a trace is kept)", key=f"ck_{x['id']}_{ver}")
                if st.button("Revert", disabled=not ok, key=f"rv_{x['id']}_{ver}"):
                    try:
                        r = c.revert_payout(conn, x["id"], why)
                        st.session_state["flash"] = [f"Reverted {r['kind']} of job {r['job_no']} ({r['amount']:,.2f})."]
                    except ValueError as ex:
                        st.session_state["flash"] = [str(ex)]
                    st.session_state["hist_ver"] = ver + 1
                    st.rerun()
    if len(p) > 1:
        with st.expander("Move several payments at once"):
            tbl = pd.DataFrame([{"Move": False, "Cycle": label(x["cycle"]), "Type": KIND_TXT[x["kind"]], "Job": x["job_no"], "Customer": x["job_name"],
                                 "Sales": x["salesperson"], "Paid": x["amount"]} for x in p])
            ed = st.data_editor(tbl, hide_index=True, width="stretch", key=f"mv_tbl_{cyc}_{len(p)}_{ver}", disabled=[k for k in tbl.columns if k != "Move"])
            ids = [x["id"] for x, m in zip(p, ed["Move"]) if m]
            cur = c.cycle_of(now)
            tgt = st.selectbox("Move the ticked payments to", CYCLES, index=CYCLES.index(cur) if cur in CYCLES else 0, format_func=label, key="mv_target")
            if st.button(f"Move {len(ids)} payments", disabled=not ids, key="mv_btn"):
                c.move_payouts(conn, ids, tgt)
                st.session_state["flash"] = [f"Moved {len(ids)} payments to {label(tgt)}."]
                st.session_state["hist_ver"] = ver + 1
                st.rerun()
    with st.expander("All columns (tax, change orders, net, rate...)"):
        st.dataframe(hist_frame(p, ["Paid date", "Cycle", "Type", "Job", "Customer", "Sales", "Original Contract", "Final Payment", "Sales Tax",
                                    "Change Orders", "Net Contract", "Rate", "Total Commission", "Paid Portion", "Card/Loan fee", "Paid",
                                    "Suggested", "Note", "Job note", "Recorded at"]), hide_index=True, width="stretch")
    rv = c.reverted_list(conn)
    if rv:
        with st.expander(f"Reverted transactions ({len(rv)})"):
            st.dataframe(pd.DataFrame([{"Reverted at": x["reverted_at"], "Job": x["job_no"], "Customer": x["job_name"], "Type": x["kind"],
                                        "Amount": x["amount"], "Cycle": label(x["cycle"]), "Reason": x["reason"]} for x in rv]), hide_index=True, width="stretch")


# ---------- Jobs
def jobs_page():
    st.markdown("## Jobs")
    jw = c.jobs_without_contract(conn)
    if jw:
        with st.expander(f"Jobs without a Contract Price ({len(jw)})"):
            st.dataframe(pd.DataFrame(jw).rename(columns={"job_no": "Job", "job_name": "Job name", "salesperson": "Salesperson",
                                                          "received": "Payments Received", "reason": "Reason"}), hide_index=True, width="stretch")
    allj = by_saler(_all)
    if not allj:
        st.info("No data yet.")
        return
    df = pd.DataFrame(allj)[["job_no", "job_name", "salesperson", "pct", "state", "prepaid_amount", "prepaid_cycle", "final_amount", "final_cycle", "rate", "excluded"]]
    ed = st.data_editor(df, hide_index=True, key="all", width="stretch", disabled=[x for x in df.columns if x != "rate"])
    if st.button("Save rates"):
        for _, r in ed.iterrows():
            c.set_rate(conn, r["job_no"], float(r["rate"]))
        st.session_state["flash"] = ["Rates saved"]
        st.rerun()


# ---------- Settings
def import_section():
    st.markdown("#### History (app)")
    st.caption("Export saves the whole payment history (payments, reverted payments and the 'remove change orders' choices) into one file. "
               "Copy that file to the other computer and import it there. Importing normally only ADDS what is missing (it never overwrites or deletes); "
               "tick 'Replace the whole history' to delete the current history and use the file instead. A backup of the current history is made first either way. Importing the same file twice is safe.")
    inc_set = st.checkbox("Also include settings (excluded jobs)", value=True, key="exp_set")
    bundle = c.export_bundle(conn, {"excluded_jobs": S["excluded_jobs"]} if inc_set else {})
    st.download_button(f"Export history ({len(bundle['payouts'])} payments)", data=json.dumps(bundle, ensure_ascii=False, indent=1),
                       file_name=f"commission_history_{date.today():%Y%m%d}.json", mime="application/json", key="exp_btn")

    st.divider()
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


@st.dialog("Settings", width="large", on_dismiss="rerun")
def settings_dialog():
    for m_ in st.session_state.pop("dlg_msgs", []):
        st.success(m_)
    names = ["Box and data files", "Commission rules", "Excluded jobs", "Import and backup"] + ([] if boxapi.IN_BROWSER else ["Quit"])
    tabs = st.tabs(names)
    with tabs[0]:
        _box_section()
        errs = st.session_state.get("sync_err", _sync["errors"])
        fs = c.folder_sources(S.get("box_data_dir", "")) if S.get("box_data_dir") else {}
        for key, title in (("js", "Jobsites"), ("co", "ChangeOrders"), ("jf", "Invoice Payments")):
            if errs.get(key):
                st.error(errs[key])
            else:
                st.caption(f"{title}: {Path(fs[key]).name if fs.get(key) else 'not found in the Box data folder'}")
        if st.button("Reload the Box files now", key="rl_all"):
            persist(sigs={})
            st.rerun()
        with st.expander("Advanced: data folder"):
            st.caption("Where the payment history and settings are stored (history file: payout_history.db).")
            nd = st.text_input("Data folder", value=data_dir, label_visibility="collapsed")
            if st.button("Switch folder", disabled=nd.strip() == data_dir):
                c.write_boot(data_dir=nd.strip())
                st.rerun()
    with tabs[1]:
        r1, r2 = st.columns(2)
        t_ = r1.number_input("Tolerance around 50% (±%)", 0.0, 20.0, float(S["tol"] * 100), 0.5)
        f_ = r2.number_input("Final when reached ≥ (%)", 90.0, 100.0, float(S["final_min"] * 100), 0.5)
        persist(tol=t_ / 100, final_min=f_ / 100)
        co_ignore_box([r for r in _all if r["state"] in ("READY_FINAL", "PREPAID")], "set_coi")
    with tabs[2]:
        opts = {r["job_no"]: f"{r['job_no']} · {r['job_name']} · {r['salesperson'] or '?'}" for r in _all}
        chosen = st.multiselect("Excluded jobs (hidden from every list)", list(opts), format_func=opts.get, default=[j for j in S["excluded_jobs"] if j in opts])
        persist(excluded_jobs=sorted((EXC - set(opts)) | set(chosen)))
    with tabs[3]:
        import_section()
    if not boxapi.IN_BROWSER:
        with tabs[4]:
            if st.button("Quit the program", key="btn_quit"):
                quit_app()
    if st.button("Done", type="primary", key="dlg_done"):
        st.rerun()


def quit_app():
    import threading
    st.success("The program has stopped. You can close this browser tab.")
    st.session_state.clear()
    threading.Timer(0.8, os._exit, args=(0,)).start()
    st.stop()


# ---------- which page
if open_settings:
    settings_dialog()
if "_open_job" in st.session_state:
    job_dialog(*st.session_state.pop("_open_job"))
if searching:
    search_page()
elif page == "History":
    history_page()
elif page == "Jobs":
    jobs_page()
else:
    pay_page()

# ---------- end of every run: write any history change made in this run to the shared folder
_hist_sync()
if USE_API and boxapi.IN_BROWSER:                                   # web page: no background thread, so send the changes of this run to Box now
    boxapi.push_now(CACHE, SETFILE)                                 # (does nothing in the preview)
    if boxapi.BG.error:
        st.warning(f"Changes could not be sent to Box yet: {boxapi.BG.error}")
