"""Box over the internet (Box API, OAuth 2.0 user login) - no Box Drive needed.

The person signs in with Box in the browser (their own account, so Box permissions are theirs, not the app's).
The four shared-link folders (settings, data, history, notes) are mirrored into a small local cache folder; the rest of the app keeps
working on that cache, and every local change is uploaded back to Box by a background thread. Standard library only.

Everything private (client secret, tokens) is stored in ONE file in the user's home folder: ~/.commission_tracker_box.json
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

API = os.environ.get("BOX_API_BASE", "https://api.box.com")
UPLOAD = os.environ.get("BOX_UPLOAD_BASE", "https://upload.box.com")
AUTH = os.environ.get("BOX_AUTH_BASE", "https://account.box.com")
DEFAULT_CLIENT_ID = "avf5frgucicodp3lt7gu1p7gdss8g69r"
DEFAULT_REDIRECT = "http://localhost:8501"
DEFAULT_URLS = {
    "settings": "https://guilingroup.app.box.com/folder/449721199175",
    "data": "https://guilingroup.app.box.com/folder/449715244614",
    "hist": "https://guilingroup.app.box.com/folder/449716429232",
    "notes": "https://guilingroup.app.box.com/folder/449723997078",
}
# "Total to pay per salesperson in a cycle" exports are copied into this folder
TOTALS_URL = "https://guilingroup.app.box.com/folder/450455624760"
RETIRED_LINKS = {"4eb2114fb795d18a", "ad182c0b113f6e36", "28513bc02ca160ad", "51177b7eb79e0fb4"}
LOCK = threading.RLock()
IN_BROWSER = sys.platform == "emscripten"          # running inside the web page (stlite / Pyodide): no threads, no sockets - Box is reached with XMLHttpRequest


# The preview page only READS Box. Set by preview/index.html (CT_PREVIEW=1).
READ_ONLY = os.environ.get("CT_PREVIEW") == "1"


class BoxError(Exception):
    pass


class BoxAuthError(BoxError):
    """Not signed in (or the sign-in expired): the person must sign in again."""


class BoxConflict(BoxError):
    pass


# ---------------------------------------------------------------- private file (client secret + tokens)
def cred_path() -> Path:
    return Path(os.environ.get("CT_BOX_CRED") or (Path.home() / ".commission_tracker_box.json"))


def _retired(url: str) -> bool:
    token = url.split("/s/", 1)[1].split("?")[0].strip("/ ") if "/s/" in url else ""
    return hashlib.sha256(token.encode()).hexdigest()[:16] in RETIRED_LINKS


def load() -> dict:
    try:
        d = json.loads(cred_path().read_text(encoding="utf-8")) if cred_path().exists() else {}
    except (ValueError, OSError):
        d = {}
    d.setdefault("client_id", os.environ.get("CT_CLIENT_ID") or DEFAULT_CLIENT_ID)
    d.setdefault("redirect", DEFAULT_REDIRECT)
    if os.environ.get("CT_REDIRECT"):                  # web page: the page's own address
        d["redirect"] = os.environ["CT_REDIRECT"]
    if os.environ.get("CT_CLIENT_SECRET"):             # web page: the secret typed into the page, kept in this browser only
        d["client_secret"] = os.environ["CT_CLIENT_SECRET"]
    d["urls"] = {**DEFAULT_URLS, **{k: v for k, v in (d.get("urls") or {}).items() if v and not _retired(v)}}
    d.setdefault("ids", {})
    d.setdefault("mirror", {})
    return d


def save(d: dict) -> None:
    with LOCK:
        p = cred_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, p)


def configured() -> bool:
    d = load()
    return bool(d.get("client_id") and d.get("client_secret"))


def signed_in() -> bool:
    return bool(load().get("refresh_token"))


def set_config(client_id: str, client_secret: str, redirect: str, urls: dict) -> None:
    with LOCK:
        d = load()
        d["client_id"] = client_id.strip() or DEFAULT_CLIENT_ID
        if client_secret.strip():
            d["client_secret"] = client_secret.strip()
        d["redirect"] = redirect.strip() or DEFAULT_REDIRECT
        new_urls = {k: (urls.get(k) or DEFAULT_URLS[k]).strip() for k in DEFAULT_URLS}
        if new_urls != d["urls"]:
            d["ids"] = {}                                   # other folders: forget the folder ids
        d["urls"] = new_urls
        save(d)


def sign_out() -> None:
    with LOCK:
        d = load()
        for k in ("access_token", "refresh_token", "expires_at", "state", "ids", "mirror"):
            d.pop(k, None)
        save(d)


# ---------------------------------------------------------------- OAuth
def authorize_url() -> str:
    with LOCK:
        d = load()
        if not d.get("state"):
            d["state"] = secrets.token_urlsafe(16)
            save(d)
        q = urllib.parse.urlencode({"response_type": "code", "client_id": d["client_id"], "redirect_uri": d["redirect"], "state": d["state"]})
        return f"{AUTH}/api/oauth2/authorize?{q}"


def _token_request(form: dict) -> dict:
    st, body = _http("POST", f"{API}/oauth2/token", {"Content-Type": "application/x-www-form-urlencoded"}, urllib.parse.urlencode(form).encode())
    try:
        j = json.loads(body or b"{}")
    except ValueError:
        j = {}
    if st != 200 or "access_token" not in j:
        raise BoxAuthError(j.get("error_description") or j.get("error") or f"Box refused the sign-in (HTTP {st})")
    return j


def _store_tokens(d: dict, j: dict) -> None:
    d["access_token"] = j["access_token"]
    if j.get("refresh_token"):
        d["refresh_token"] = j["refresh_token"]
    d["expires_at"] = time.time() + int(j.get("expires_in", 3600))
    save(d)


def exchange_code(code: str, state: str) -> None:
    """Finish the sign-in: the browser came back with ?code=...&state=..."""
    with LOCK:
        d = load()
        if not d.get("client_secret"):
            raise BoxAuthError("The Client Secret is not saved yet.")
        if d.get("state") and state != d["state"] or (not d.get("state") and not IN_BROWSER):
            raise BoxAuthError("The sign-in answer does not match this request (state). Press 'Sign in with Box' again.")
        j = _token_request({"grant_type": "authorization_code", "code": code, "client_id": d["client_id"], "client_secret": d["client_secret"],
                            "redirect_uri": d["redirect"]})
        d.pop("state", None)
        _store_tokens(d, j)


def access_token(force: bool = False) -> str:
    with LOCK:
        d = load()
        if not d.get("refresh_token"):
            raise BoxAuthError("Not signed in to Box.")
        if not force and d.get("access_token") and d.get("expires_at", 0) - 60 > time.time():
            return d["access_token"]
        try:
            j = _token_request({"grant_type": "refresh_token", "refresh_token": d["refresh_token"], "client_id": d["client_id"],
                                "client_secret": d.get("client_secret", "")})
        except BoxAuthError:
            for k in ("access_token", "refresh_token", "expires_at"):
                d.pop(k, None)
            save(d)
            raise BoxAuthError("The Box sign-in has expired. Please sign in again.")
        _store_tokens(d, j)
        return d["access_token"]


# ---------------------------------------------------------------- HTTP
def _http_browser(method: str, url: str, headers: dict | None, data: bytes | None) -> tuple[int, bytes]:
    """Synchronous XMLHttpRequest (allowed inside the Pyodide web worker). Box must list this page's address under CORS Domains."""
    import js
    from pyodide.ffi import to_js
    x = js.XMLHttpRequest.new()
    try:
        x.open(method, url, False)
        x.responseType = "arraybuffer"
        for k, v in (headers or {}).items():
            x.setRequestHeader(k, v)
        x.send(to_js(data) if data is not None else None)
    except Exception as e:
        raise BoxError(f"The browser could not reach Box ({e}). Check the internet connection and that this page's address is in the Box app's CORS Domains.")
    st = int(x.status)
    if st == 0:
        raise BoxError("The browser blocked or could not complete the request to Box. Most likely this page's address is not listed in the Box app "
                       "(Developer Console → Configuration → CORS Domains), or there is no internet connection.")
    return st, bytes(x.response.to_py())


def _http(method: str, url: str, headers: dict | None = None, data: bytes | None = None, timeout: int = 60) -> tuple[int, bytes]:
    if IN_BROWSER:
        return _http_browser(method, url, headers, data)
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (urllib.error.URLError, OSError) as e:
        raise BoxError(f"Cannot reach Box ({getattr(e, 'reason', e)}). Check the internet connection.")


def api(method: str, url: str, *, headers: dict | None = None, data: bytes | None = None) -> tuple[int, bytes]:
    if READ_ONLY and method.upper() != "GET":                 # last line of defence: no create, upload or change
        raise BoxError("Preview mode: nothing is written to Box.")
    for attempt in (0, 1):
        h = {"Authorization": f"Bearer {access_token(force=attempt == 1)}", **(headers or {})}
        st, body = _http(method, url, h, data)
        if st == 401 and attempt == 0:
            continue
        break
    if st == 401:
        raise BoxAuthError("The Box sign-in is no longer valid. Please sign in again.")
    return st, body


def _json(body: bytes) -> dict:
    try:
        return json.loads(body or b"{}")
    except ValueError:
        return {}


def _sha(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- folders / files
def folder_id_of(text: str) -> str:
    """A folder id, or a Box address containing one (.../folder/123456789?...), -> the id; '' when it is a shared link."""
    import re
    t = (text or "").strip()
    if t.isdigit():
        return t
    m = re.search(r"/folder/(\d+)", t)
    return m.group(1) if m else ""


def _link_variants(url: str) -> list[str]:
    """The same shared link written in the ways Box may know it: as typed, on the *.app.box.com host (company sub-domain), on app.box.com."""
    import re
    out = [url]
    m = re.match(r"https?://([^/]+)/s/([A-Za-z0-9]+)", url)
    if m:
        host, token = m.group(1).lower(), m.group(2)
        if host.endswith(".box.com") and not host.endswith(".app.box.com") and host != "app.box.com":
            out.append(f"https://{host[:-len('.box.com')]}.app.box.com/s/{token}")
        out += [f"https://app.box.com/s/{token}", f"https://{host}/s/{token}"]
    seen: list[str] = []
    for v in out:
        if v not in seen:
            seen.append(v)
    return seen


def resolve(url: str) -> str:
    """Folder id of a Box folder given as its address in the browser (.../folder/123...) or as a shared link (needs access to that link)."""
    fid = folder_id_of(url)
    if fid:
        return fid
    d = load()
    if url in d["ids"]:
        return d["ids"][url]
    tried = []
    for v in _link_variants(url):
        st, body = api("GET", f"{API}/2.0/shared_items?fields=id,type,name", headers={"BoxApi": f"shared_link={v}"})
        j = _json(body)
        if st == 200 and j.get("type") == "folder":
            with LOCK:
                d = load()
                d["ids"][url] = j["id"]
                save(d)
            return j["id"]
        tried.append(f"{v} -> HTTP {st} {j.get('code') or ''} {j.get('message') or ''}".strip())
        if st == 200:
            raise BoxError(f"This Box link must be a FOLDER link: {url}")
    raise BoxError("Box did not let the app open this shared link, although you can open it in the browser. What Box answered: " + " | ".join(tried)
                   + ". (If it says 'insufficient scope' / 403: the Box app needs the scope 'Read all files and folders'. "
                   "If it says 404: paste the folder address from the browser, e.g. https://….app.box.com/folder/123456789.)")


def list_folder(folder_id: str) -> list[dict]:
    out, offset = [], 0
    while True:
        st, body = api("GET", f"{API}/2.0/folders/{folder_id}/items?limit=1000&offset={offset}&fields=id,name,type,etag,sha1,size")
        if st != 200:
            raise BoxError(f"Cannot read the Box folder {folder_id} (HTTP {st}: {_json(body).get('message', '')}). "
                           "Check that the account you signed in with can open this folder in Box, and that the Box app has the scope 'Read all files and folders'.")
        j = _json(body)
        out += j.get("entries", [])
        offset += len(j.get("entries", []))
        if not j.get("entries") or offset >= j.get("total_count", 0):
            return out


def download(file_id: str, dest: Path) -> None:
    st, body = api("GET", f"{API}/2.0/files/{file_id}/content")
    if st != 200:
        raise BoxError(f"Cannot download a file from Box ({st}).")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_bytes(body)
    os.replace(tmp, dest)


def _multipart(attrs: dict, name: str, content: bytes) -> tuple[bytes, str]:
    b = uuid.uuid4().hex
    parts = [f"--{b}\r\nContent-Disposition: form-data; name=\"attributes\"\r\n\r\n{json.dumps(attrs)}\r\n".encode(),
             f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode(),
             content, f"\r\n--{b}--\r\n".encode()]
    return b"".join(parts), f"multipart/form-data; boundary={b}"


def upload(folder_id: str, path: Path, file_id: str | None = None, etag: str | None = None) -> dict:
    """New file in the folder, or a NEW VERSION of file_id (guarded by If-Match: etag). Returns the Box file entry."""
    content = path.read_bytes()
    if file_id:
        body, ctype = _multipart({"name": path.name}, path.name, content)
        h = {"Content-Type": ctype, **({"If-Match": etag} if etag else {})}
        st, resp = api("POST", f"{UPLOAD}/api/2.0/files/{file_id}/content", headers=h, data=body)
    else:
        body, ctype = _multipart({"name": path.name, "parent": {"id": folder_id}}, path.name, content)
        st, resp = api("POST", f"{UPLOAD}/api/2.0/files/content", headers={"Content-Type": ctype}, data=body)
    if st in (409, 412):
        raise BoxConflict("The file was changed on Box in the meantime.")
    if st not in (200, 201):
        raise BoxError(f"Upload to Box failed ({st}): {_json(resp).get('message', '')}")
    return _json(resp)["entries"][0]


def save_export(url: str, name: str, content: bytes) -> str:
    """Put an exported file into a Box folder. A file with the same name gets a new version (Box keeps the old ones).
    Returns "replaced" or "created"."""
    import tempfile
    if READ_ONLY:
        raise BoxError("Preview mode: nothing is written to Box.")
    with LOCK:
        fid = resolve(url)
        old = next((it["id"] for it in list_folder(fid) if it["type"] == "file" and it["name"].lower() == name.lower()), None)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / name
            p.write_bytes(content)
            upload(fid, p, old)
    return "replaced" if old else "created"


def _subfolder(parent_id: str, name: str) -> str:
    for it in list_folder(parent_id):
        if it["type"] == "folder" and it["name"] == name:
            return it["id"]
    st, body = api("POST", f"{API}/2.0/folders", headers={"Content-Type": "application/json"},
                   data=json.dumps({"name": name, "parent": {"id": parent_id}}).encode())
    if st not in (200, 201):
        raise BoxError(f"Cannot create the folder '{name}' on Box ({st}).")
    return _json(body)["id"]


def diagnose() -> list[str]:
    """Plain-text report: who is signed in, what Box answers for each folder link, how the call is made. For the 'Test Box connection' button."""
    out = [f"Runs in: {'web page (XMLHttpRequest)' if IN_BROWSER else 'desktop (Python)'}", f"Redirect URI: {load()['redirect']}"]
    try:
        st, body = api("GET", f"{API}/2.0/users/me?fields=id,name,login,enterprise")
        j = _json(body)
        out.append(f"Signed in as: {j.get('name')} <{j.get('login')}>  enterprise: {(j.get('enterprise') or {}).get('name')}  (HTTP {st})")
    except BoxError as e:
        out.append(f"users/me failed: {e}")
        return out
    for name, url in load()["urls"].items():
        fid = folder_id_of(url)
        if fid:
            st, body = api("GET", f"{API}/2.0/folders/{fid}?fields=id,name,permissions")
            j = _json(body)
            out.append(f"[{name}] folder id {fid}: HTTP {st} {j.get('name') or j.get('message') or ''}")
            continue
        for v in _link_variants(url):
            st, body = api("GET", f"{API}/2.0/shared_items?fields=id,type,name", headers={"BoxApi": f"shared_link={v}"})
            j = _json(body)
            out.append(f"[{name}] {v}: HTTP {st} {j.get('name') or ''} {j.get('code') or ''} {j.get('message') or ''}".strip())
            if st == 200:
                break
    return out


# ---------------------------------------------------------------- mirror: Box folders <-> local cache
def roots(settings_file: str) -> dict:
    """name -> {url, match(filename), push}. settings / hist / notes are read AND written; data is read only."""
    u = load()["urls"]
    data_ok = ("jobsites", "changeorders", "invoice")
    ext_ok = (".xlsx", ".xlsm", ".xls", ".csv")
    return {
        "settings": {"url": u["settings"], "push": True, "match": lambda n: n == settings_file},
        "data": {"url": u["data"], "push": False, "match": lambda n: n.lower().startswith(data_ok) and n.lower().endswith(ext_ok)},
        "hist": {"url": u["hist"], "push": True, "match": lambda n: n == "commission_history_latest.json"},
        "notes": {"url": u["notes"], "push": True, "match": lambda n: n.lower().endswith(".json")},
    }


def pull(cache: Path, settings_file: str) -> list[str]:
    """Box -> cache. A local file that has changes not yet uploaded is never overwritten. Returns the names of the files downloaded."""
    got: list[str] = []
    with LOCK:
        for name, r in roots(settings_file).items():
            fid = resolve(r["url"])
            d = Path(cache) / name
            d.mkdir(parents=True, exist_ok=True)
            cr = load()
            for it in list_folder(fid):
                if it["type"] != "file" or not r["match"](it["name"]):
                    continue
                key, local = f"{name}/{it['name']}", d / it["name"]
                m = cr["mirror"].get(key)
                if local.exists():
                    sha = _sha(local)
                    if m and m["sha1"] != sha and r["push"]:
                        continue                                   # local change waiting for upload
                    if sha == it.get("sha1"):
                        cr["mirror"][key] = {"id": it["id"], "etag": it["etag"], "sha1": sha}
                        continue
                download(it["id"], local)
                cr["mirror"][key] = {"id": it["id"], "etag": it["etag"], "sha1": _sha(local)}
                got.append(key)
            save(cr)
    return got


def push(cache: Path, settings_file: str) -> list[str]:
    """cache -> Box for the writable folders: new or changed files (and the files in a 'backup' subfolder). Returns what was uploaded."""
    sent: list[str] = []
    if READ_ONLY:
        return sent
    with LOCK:
        for name, r in roots(settings_file).items():
            d = Path(cache) / name
            if not r["push"] or not d.is_dir():
                continue
            files = [(p, "") for p in d.iterdir() if p.is_file() and not p.name.endswith((".tmp", ".part"))]
            if (d / "backup").is_dir():
                files += [(p, "backup") for p in (d / "backup").iterdir() if p.is_file() and not p.name.endswith((".tmp", ".part"))]
            for p, sub in files:
                cr = load()
                key = f"{name}/{sub + '/' if sub else ''}{p.name}"
                m = cr["mirror"].get(key)
                sha = _sha(p)
                if m and m["sha1"] == sha:
                    continue
                if sub and m:
                    continue                                       # backups are written once
                fid = resolve(r["url"])
                if sub:
                    bid = cr["ids"].get(f"{r['url']}#backup") or _subfolder(fid, sub)
                    cr = load()
                    cr["ids"][f"{r['url']}#backup"] = bid
                    save(cr)
                    fid = bid
                try:
                    ent = upload(fid, p, m["id"] if m else None, m["etag"] if m else None)
                except BoxConflict:                                # Box changed too: Box wins locally, the history merge re-adds anything missing
                    if m:
                        download(m["id"], p)
                        cr = load()
                        cr["mirror"][key] = {"id": m["id"], "etag": m["etag"], "sha1": _sha(p)}
                        save(cr)
                        pull_one_etag(cr, key, m["id"], p)
                    continue
                cr = load()
                cr["mirror"][key] = {"id": ent["id"], "etag": ent["etag"], "sha1": sha}
                save(cr)
                sent.append(key)
    return sent


def pull_one_etag(cr: dict, key: str, file_id: str, p: Path) -> None:
    st, body = api("GET", f"{API}/2.0/files/{file_id}?fields=etag,sha1")
    if st == 200:
        j = _json(body)
        cr = load()
        cr["mirror"][key] = {"id": file_id, "etag": j.get("etag", ""), "sha1": _sha(p)}
        save(cr)


# ---------------------------------------------------------------- background uploader (the app keeps running, changes reach Box within seconds)
class _Bg:
    thread: threading.Thread | None = None
    error: str = ""
    last_ok: float = 0.0
    cache: Path | None = None
    settings_file: str = ""


BG = _Bg()


def start_background(cache: Path, settings_file: str, every: float = 6.0) -> None:
    BG.cache, BG.settings_file = Path(cache), settings_file
    if IN_BROWSER:                                          # no threads in the browser: the app uploads at the end of every run instead
        return
    if BG.thread and BG.thread.is_alive():
        return

    def loop():
        while True:
            time.sleep(every)
            try:
                if signed_in() and BG.cache:
                    push(BG.cache, BG.settings_file)
                    BG.error, BG.last_ok = "", time.time()
            except Exception as e:                                  # keep trying; the screen shows the message
                BG.error = str(e)

    BG.thread = threading.Thread(target=loop, name="box-uploader", daemon=True)
    BG.thread.start()


def flush(cache: Path, settings_file: str) -> list[str]:
    """Upload right now (used before leaving)."""
    return push(Path(cache), settings_file)


def push_now(cache: Path, settings_file: str) -> None:
    """Upload local changes now; the message of a failure is kept for the screen (used in the web page, where there is no background thread)."""
    try:
        push(Path(cache), settings_file)
        BG.error, BG.last_ok = "", time.time()
    except Exception as e:
        BG.error = str(e)
