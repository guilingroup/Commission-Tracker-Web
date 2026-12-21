"""A tiny fake of the Box API (only what commission/boxapi.py uses) for tests."""
import hashlib, json, re, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs


class FakeBox:
    def __init__(self, links):
        self.folders = {}          # id -> {"name","files":{fid: {...}}, "subs":{name: id}}
        self.links = {}            # shared url -> folder id
        self.files = {}            # fid -> {"name","data","etag","folder"}
        self.n = 100
        self.tokens = 0
        self.valid_access = set()
        self.refresh_ok = set()
        for name, url in links.items():
            fid = self._id()
            self.folders[fid] = {"name": name, "files": [], "subs": {}}
            self.links[url] = fid
        self.srv = HTTPServer(("127.0.0.1", 0), self._handler())
        self.base = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def _id(self):
        self.n += 1
        return str(self.n)

    def add(self, folder_name, fname, data: bytes):
        fid = next(i for i, f in self.folders.items() if f["name"] == folder_name)
        return self._put(fid, fname, data)

    def _put(self, folder, fname, data):
        i = self._id()
        self.files[i] = {"name": fname, "data": data, "etag": "0", "folder": folder}
        self.folders[folder]["files"].append(i)
        return i

    def entry(self, i):
        f = self.files[i]
        return {"type": "file", "id": i, "name": f["name"], "etag": f["etag"], "sha1": hashlib.sha1(f["data"]).hexdigest()}

    def _handler(self):
        box = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def _send(self, code, obj=None, raw=None):
                b = raw if raw is not None else json.dumps(obj or {}).encode()
                self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

            def _auth(self):
                t = (self.headers.get("Authorization") or "").replace("Bearer ", "")
                if t not in box.valid_access:
                    self._send(401, {"message": "unauthorized"}); return False
                return True

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0); body = self.rfile.read(n)
                p = urlparse(self.path).path
                if p == "/oauth2/token":
                    f = {k: v[0] for k, v in parse_qs(body.decode()).items()}
                    if f.get("grant_type") == "authorization_code" and f.get("code") == "GOODCODE" and f.get("client_secret") == "sec":
                        box.tokens += 1; a = f"acc{box.tokens}"; box.valid_access.add(a); box.refresh_ok.add(f"ref{box.tokens}")
                        return self._send(200, {"access_token": a, "refresh_token": f"ref{box.tokens}", "expires_in": 3600})
                    if f.get("grant_type") == "refresh_token" and f.get("refresh_token") in box.refresh_ok:
                        box.refresh_ok.discard(f["refresh_token"]); box.tokens += 1; a = f"acc{box.tokens}"; box.valid_access.add(a); box.refresh_ok.add(f"ref{box.tokens}")
                        return self._send(200, {"access_token": a, "refresh_token": f"ref{box.tokens}", "expires_in": 3600})
                    return self._send(400, {"error": "invalid_grant", "error_description": "bad"})
                if not self._auth():
                    return
                if p == "/2.0/folders":
                    j = json.loads(body); fid = box._id(); par = box.folders[j["parent"]["id"]]
                    box.folders[fid] = {"name": j["name"], "files": [], "subs": {}}; par["subs"][j["name"]] = fid
                    return self._send(201, {"id": fid})
                m = re.match(r"/api/2.0/files/(content|(\d+)/content)$", p)
                if m:
                    raw = body.split(b"\r\n\r\n", 2)
                    attrs = json.loads(raw[1].split(b"\r\n")[0]); data = raw[2].rsplit(b"\r\n--", 1)[0]
                    if m.group(2):
                        f = box.files[m.group(2)]
                        if self.headers.get("If-Match") and self.headers["If-Match"] != f["etag"]:
                            return self._send(412, {"message": "etag"})
                        f["data"] = data; f["etag"] = str(int(f["etag"]) + 1)
                        return self._send(201, {"entries": [box.entry(m.group(2))]})
                    par = attrs["parent"]["id"]
                    if any(box.files[i]["name"] == attrs["name"] for i in box.folders[par]["files"]):
                        return self._send(409, {"message": "exists"})
                    return self._send(201, {"entries": [box.entry(box._put(par, attrs["name"], data))]})
                self._send(404, {})

            def do_GET(self):
                u = urlparse(self.path); p = u.path
                if not self._auth():
                    return
                if p == "/2.0/shared_items":
                    url = (self.headers.get("BoxApi") or "").replace("shared_link=", "")
                    if url not in box.links:
                        return self._send(404, {})
                    return self._send(200, {"type": "folder", "id": box.links[url]})
                m = re.match(r"/2.0/folders/(\d+)/items", p)
                if m:
                    f = box.folders[m.group(1)]
                    ents = [box.entry(i) for i in f["files"]] + [{"type": "folder", "id": i, "name": n} for n, i in f["subs"].items()]
                    return self._send(200, {"entries": ents, "total_count": len(ents)})
                m = re.match(r"/2.0/files/(\d+)/content", p)
                if m:
                    return self._send(200, raw=box.files[m.group(1)]["data"])
                m = re.match(r"/2.0/files/(\d+)$", p)
                if m:
                    return self._send(200, box.entry(m.group(1)))
                self._send(404, {})
        return H
