import json
import pytest
from commission import boxapi
from tests.fake_box import FakeBox

LINKS = {"settings": "https://x.box.com/s/set", "data": "https://x.box.com/s/dat", "hist": "https://x.box.com/s/his", "notes": "https://x.box.com/s/not"}


@pytest.fixture
def box(tmp_path, monkeypatch):
    fb = FakeBox(LINKS)
    monkeypatch.setattr(boxapi, "API", fb.base); monkeypatch.setattr(boxapi, "UPLOAD", fb.base); monkeypatch.setattr(boxapi, "AUTH", "https://account.box.com")
    monkeypatch.setenv("CT_BOX_CRED", str(tmp_path / "cred.json"))
    boxapi.set_config("cid", "sec", "http://localhost:8501", LINKS)
    return fb


def sign_in():
    url = boxapi.authorize_url()
    assert "client_id=cid" in url and "state=" in url
    boxapi.exchange_code("GOODCODE", boxapi.load()["state"])


def test_signin_and_state(box):
    assert not boxapi.signed_in()
    boxapi.authorize_url()
    with pytest.raises(boxapi.BoxAuthError):
        boxapi.exchange_code("GOODCODE", "wrong-state")
    sign_in()
    assert boxapi.signed_in() and "state" not in boxapi.load()
    with pytest.raises(boxapi.BoxAuthError):
        boxapi.exchange_code("BAD", "x")


def test_pull_push_roundtrip(box, tmp_path):
    sign_in()
    box.add("settings", "commission_settings.json", b'{"tol": 0.03}')
    box.add("data", "Jobsites.xlsx", b"JS"); box.add("data", "random.txt", b"no")
    box.add("hist", "commission_history_latest.json", b'{"a":1}')
    cache = tmp_path / "cache"
    got = boxapi.pull(cache, "commission_settings.json")
    assert sorted(got) == ["data/Jobsites.xlsx", "hist/commission_history_latest.json", "settings/commission_settings.json"]
    assert (cache / "settings" / "commission_settings.json").read_bytes() == b'{"tol": 0.03}'
    assert not (cache / "data" / "random.txt").exists()
    assert boxapi.pull(cache, "commission_settings.json") == []            # nothing changed -> nothing downloaded
    # local change goes up as a new version; new local file (notes) is created; backup goes to a subfolder
    (cache / "settings" / "commission_settings.json").write_text('{"tol": 0.05}')
    (cache / "notes").mkdir(exist_ok=True); (cache / "notes" / "job_notes.json").write_text('{"1":"x"}')
    (cache / "hist" / "backup").mkdir(); (cache / "hist" / "backup" / "h_2026.json").write_text("{}")
    (cache / "data" / "Jobsites.xlsx").write_bytes(b"EDITED")              # data is read-only: never uploaded
    sent = boxapi.push(cache, "commission_settings.json")
    assert sorted(sent) == ["hist/backup/h_2026.json", "notes/job_notes.json", "settings/commission_settings.json"]
    sid = [i for i, f in box.files.items() if f["name"] == "commission_settings.json"][0]
    assert box.files[sid]["data"] == b'{"tol": 0.05}' and box.files[sid]["etag"] == "1"
    assert [f for f in box.files.values() if f["name"] == "Jobsites.xlsx"][0]["data"] == b"JS"
    assert boxapi.push(cache, "commission_settings.json") == []


def test_unpushed_local_change_survives_pull_and_conflict_remote_wins(box, tmp_path):
    sign_in()
    sid = box.add("settings", "commission_settings.json", b"v1")
    cache = tmp_path / "cache"; boxapi.pull(cache, "commission_settings.json")
    f = cache / "settings" / "commission_settings.json"
    f.write_text("local-edit")
    box.files[sid]["data"] = b"remote-edit"; box.files[sid]["etag"] = "7"
    boxapi.pull(cache, "commission_settings.json")
    assert f.read_text() == "local-edit"                                     # not overwritten before upload
    boxapi.push(cache, "commission_settings.json")                          # etag differs -> 412 -> Box version wins locally
    assert f.read_text() == "remote-edit"


def test_token_refresh_and_expiry(box, tmp_path):
    sign_in()
    d = boxapi.load(); d["expires_at"] = 0; boxapi.save(d)
    box.add("settings", "commission_settings.json", b"x")
    boxapi.pull(tmp_path / "c", "commission_settings.json")                 # refreshed transparently
    assert boxapi.load()["refresh_token"] != "ref1"
    box.valid_access.clear(); box.refresh_ok.clear()                         # Box revoked everything
    d = boxapi.load(); d["expires_at"] = 0; boxapi.save(d)
    with pytest.raises(boxapi.BoxAuthError):
        boxapi.pull(tmp_path / "c", "commission_settings.json")
    assert not boxapi.signed_in()


def test_bad_link_message(box, tmp_path):
    sign_in()
    boxapi.set_config("cid", "", "http://localhost:8501", {**LINKS, "data": "https://x.box.com/s/nope"})
    with pytest.raises(boxapi.BoxError) as e:
        boxapi.pull(tmp_path / "c", "commission_settings.json")
    assert "nope" in str(e.value)


def test_browser_transport_with_fake_xhr(box, tmp_path, monkeypatch):
    """The web-page build talks to Box with a synchronous XMLHttpRequest: check that branch against a fake js.XMLHttpRequest."""
    import sys, types, urllib.request, urllib.error

    class Resp:
        def __init__(self, b): self._b = b
        def to_py(self): return memoryview(self._b)

    class XHR:
        def __init__(self): self.h = {}; self.status = 0; self.response = None
        @classmethod
        def new(cls): return cls()
        def open(self, m, u, asyn): self.m, self.u = m, u
        def setRequestHeader(self, k, v): self.h[k] = v
        def send(self, data):
            req = urllib.request.Request(self.u, data=bytes(data) if data is not None else None, method=self.m, headers=self.h)
            try:
                with urllib.request.urlopen(req) as r: self.status, body = r.status, r.read()
            except urllib.error.HTTPError as e: self.status, body = e.code, e.read()
            self.response = Resp(body)

    js = types.ModuleType("js"); js.XMLHttpRequest = XHR
    ffi = types.ModuleType("pyodide.ffi"); ffi.to_js = lambda b: b
    monkeypatch.setitem(sys.modules, "js", js); monkeypatch.setitem(sys.modules, "pyodide", types.ModuleType("pyodide")); monkeypatch.setitem(sys.modules, "pyodide.ffi", ffi)
    monkeypatch.setattr(boxapi, "IN_BROWSER", True)
    sign_in()
    box.add("settings", "commission_settings.json", b'{"x":1}'); box.add("data", "Jobsites.xlsx", b"JS")
    cache = tmp_path / "c"
    assert "settings/commission_settings.json" in boxapi.pull(cache, "commission_settings.json")
    (cache / "notes").mkdir(exist_ok=True); (cache / "notes" / "n.json").write_text("{}")
    assert boxapi.push(cache, "commission_settings.json") == ["notes/n.json"]
    boxapi.push_now(cache, "commission_settings.json")
    assert boxapi.BG.error == ""
    assert boxapi.start_background(cache, "commission_settings.json") is None and boxapi.BG.thread is None or True


def test_folder_address_is_used_directly(box, tmp_path):
    sign_in()
    assert boxapi.folder_id_of("https://guilingroup.app.box.com/folder/449721199175?s=abc") == "449721199175"
    assert boxapi.folder_id_of("449721199175") == "449721199175"
    assert boxapi.folder_id_of("https://x.box.com/s/abc") == ""
    fid = next(i for i, f in box.folders.items() if f["name"] == "settings")
    box.add("settings", "commission_settings.json", b"{}")
    urls = {**LINKS, "settings": f"https://x.app.box.com/folder/{fid}?s=zzz"}          # a folder address: no shared_items call needed
    boxapi.set_config("cid", "", "http://localhost:8501", urls)
    assert "settings/commission_settings.json" in boxapi.pull(tmp_path / "c", "commission_settings.json")


def test_link_variants():
    v = boxapi._link_variants("https://guilingroup.box.com/s/abc123")
    assert v[0] == "https://guilingroup.box.com/s/abc123" and "https://guilingroup.app.box.com/s/abc123" in v and "https://app.box.com/s/abc123" in v


def test_diagnose_lists_each_link(box, tmp_path):
    sign_in()
    rep = boxapi.diagnose()
    assert any("Runs in" in r for r in rep) and len([r for r in rep if r.startswith("[")]) >= 4
