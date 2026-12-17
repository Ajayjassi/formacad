"""CAD Connector: lets the CAD Automation web page drive the CAD program on this computer.

Listens on 127.0.0.1 only. Every request must carry the pairing token printed at start
(header X-Connector-Token). The page sends Python code written by the AI; it runs here
against the running SolidWorks (`sw`, helpers `cad`) or Inventor (`inv`). That is full
code execution on this PC, so keep the token private and review code in "Ask" mode.

  cad_connector.exe [--port 8765] [--token TOKEN] [--workdir DIR]
"""
import argparse
import base64
import contextlib
import io
import json
import os
import queue
import secrets
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from swkit import _call as _c

VERSION = "1.0.0"
MAX_BODY = 30_000_000  # AI requests carry the chat history and view images
LLM_URLS = {"nvidia": "https://integrate.api.nvidia.com/v1/chat/completions"}
LLM_KEY_VARS = {"nvidia": "NVIDIA_API_KEY"}


def _saved_key(provider):
    """Key saved as a Windows user environment variable, read fresh so a newly saved key works without a restart."""
    name = LLM_KEY_VARS.get(provider)
    if not name:
        return None
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                return winreg.QueryValueEx(k, name)[0] or None
        except OSError:
            pass
    return os.environ.get(name) or None
MAX_OUTPUT = 20_000


class Worker:
    """One thread owns all COM objects; jobs run there in order."""

    def __init__(self, workdir):
        self.jobs = queue.Queue()
        self.busy = None
        self.scope = None
        self.workdir = workdir
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        import pythoncom
        pythoncom.CoInitialize()
        while True:
            fn, box, done = self.jobs.get()
            try:
                box["value"] = fn()
            except Exception as e:  # reported to the page, never kills the worker
                box["error"] = f"{type(e).__name__}: {e}"
                box["trace"] = traceback.format_exc(limit=6)
            finally:
                self.busy = None
                done.set()

    def call(self, fn, label, timeout):
        if self.busy:
            return {"ok": False, "error": f"connector is still running: {self.busy}"}
        box, done = {}, threading.Event()
        self.busy = label
        self.jobs.put((fn, box, done))
        if not done.wait(timeout):
            return {"ok": False, "error": f"timed out after {timeout:.0f} s; the code keeps running in CAD "
                                          "and the connector accepts work again when it ends"}
        if "error" in box:
            return {"ok": False, "error": box["error"], "trace": box.get("trace", "")}
        return {"ok": True, **(box.get("value") or {})}

    # --- jobs (run on the worker thread) ---
    @staticmethod
    def _attach(progid):
        import win32com.client as wc
        try:
            return wc.GetActiveObject(progid)
        except Exception:
            return None

    def status(self):
        sw = self._attach("SldWorks.Application")
        inv = self._attach("Inventor.Application")
        info = {"version": VERSION, "workdir": self.workdir, "cad": [],
                "saved_keys": [p for p in LLM_KEY_VARS if _saved_key(p)]}
        if sw is not None:
            doc = sw.ActiveDoc
            info["cad"].append({"name": "SOLIDWORKS", "revision": _c(sw, "RevisionNumber"),
                                "active_document": _c(doc, "GetTitle") if doc is not None else None})
        if inv is not None:
            doc = inv.ActiveDocument if inv.Documents.Count else None
            info["cad"].append({"name": "Inventor", "revision": inv.SoftwareVersion.DisplayVersion,
                                "active_document": doc.DisplayName if doc is not None else None})
        return info

    def _new_scope(self):
        import math
        import pythoncom
        import win32com.client as wc
        import swkit
        sw = self._attach("SldWorks.Application")
        inv = self._attach("Inventor.Application")
        if sw is None and inv is None:
            raise RuntimeError("no CAD program is running. Open SOLIDWORKS (or Inventor) first.")
        scope = {"__name__": "cadbot_cell", "math": math, "wc": wc, "pythoncom": pythoncom,
                 "sw": sw, "inv": inv, "WORKDIR": self.workdir}
        if sw is not None:
            scope["cad"] = swkit.Kit(sw)
            scope["NOTHING"] = swkit.NOTHING
        return scope

    def run(self, code, fresh):
        if fresh or self.scope is None:
            self.scope = self._new_scope()
        out = io.StringIO()
        self.scope.pop("result", None)
        t0 = time.time()
        error = trace = None
        with contextlib.redirect_stdout(out):
            try:
                exec(compile(code, "<cell>", "exec"), self.scope)
            except Exception as e:
                error = f"{type(e).__name__}: {e}"
                trace = traceback.format_exc(limit=4).split('File "<cell>"', 1)[-1]
        text = out.getvalue()
        if len(text) > MAX_OUTPUT:
            text = text[:MAX_OUTPUT] + "\n...[output truncated]"
        res = self.scope.get("result")
        return {"stdout": text, "result": None if res is None else repr(res)[:4000], "error": error,
                "trace": trace, "seconds": round(time.time() - t0, 2)}

    def state(self):
        scope = self.scope if self.scope and self.scope.get("cad") else self._new_scope()
        cad = scope.get("cad")
        if cad is None:
            return {"note": "only Inventor is running; inspect it with code via `inv`"}
        doc = cad.sw.ActiveDoc
        if doc is None:
            return {"document": None}
        cad.doc = doc
        kind = _c(doc, "GetType")
        info = {"document": _c(doc, "GetTitle"), "type": {1: "part", 2: "assembly", 3: "drawing"}.get(kind, "?"),
                "features": [f"{n} ({t})" for n, t in cad.features()]}
        if kind == 1:
            info["equations"] = cad.vars()
            info.update(cad.mass())
        return info

    def docs(self, query):
        import swkit
        sw = self._attach("SldWorks.Application")
        if sw is None:
            raise RuntimeError("SOLIDWORKS is not running; its API reference is read from the running install")
        return {"query": query, "matches": swkit.api_search(sw, query)}

    def files(self, since):
        out = []
        for root, _, names in os.walk(self.workdir):
            for n in names:
                p = os.path.join(root, n)
                st = os.stat(p)
                if st.st_mtime >= since:
                    out.append({"path": p, "name": n, "bytes": st.st_size, "modified": st.st_mtime})
        return {"workdir": self.workdir, "files": sorted(out, key=lambda f: f["modified"])[:50]}

    def capture(self, views):
        from PIL import Image
        scope = self.scope if self.scope and self.scope.get("cad") else self._new_scope()
        cad = scope.get("cad")
        if cad is None:
            raise RuntimeError("view capture needs SOLIDWORKS")
        cad.use_active()
        images = []
        for path, name in zip(cad.capture(views), views):
            buf = io.BytesIO()
            Image.open(path).convert("RGB").save(buf, "PNG", optimize=True)
            os.remove(path)
            images.append({"view": name, "png_base64": base64.b64encode(buf.getvalue()).decode()})
        return {"images": images}


class Handler(BaseHTTPRequestHandler):
    server_version = "CADConnector/" + VERSION

    def log_message(self, fmt, *args):
        sys.stderr.write("%s  %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Connector-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Private-Network", "true")

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _allowed(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):  # blocks DNS-rebinding pages
            self._send(403, {"ok": False, "error": "bad Host header"})
            return False
        if not secrets.compare_digest(self.headers.get("X-Connector-Token", ""), self.server.token):
            self._send(401, {"ok": False, "error": "wrong or missing pairing token"})
            return False
        return True

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        if not self._allowed():
            return
        w = self.server.worker
        if self.path == "/status":
            self._send(200, w.call(w.status, "status", 20))
        elif self.path == "/state":
            self._send(200, w.call(w.state, "state", 60))
        else:
            self._send(404, {"ok": False, "error": "unknown endpoint"})

    def _screen(self):
        """The CAD window as the user sees it, for marking up (MecAgent 2.18 'Mark up the CAD screen')."""
        try:
            import swkit
            img = swkit.grab_cad_window()
            img.thumbnail((1600, 1600))
            buf = io.BytesIO()
            img.save(buf, "PNG", optimize=True)
            self._send(200, {"ok": True, "png_base64": base64.b64encode(buf.getvalue()).decode()})
        except Exception as e:
            self._send(200, {"ok": False, "error": f"{type(e).__name__}: {e}"})

    def _llm(self, body):
        """Relay a chat request to a fixed AI provider whose API blocks browser (CORS) calls.
        Only the URLs in LLM_URLS are reachable, so this is not an open proxy; the key is not logged."""
        url = LLM_URLS.get(body.get("provider"))
        key = body.get("key") or _saved_key(body.get("provider"))
        if not url or not isinstance(body.get("payload"), dict):
            return self._send(400, {"error": {"message": "need provider and payload"}})
        if not key:
            return self._send(400, {"error": {"message": "no NVIDIA key: paste it in Settings or set the NVIDIA_API_KEY environment variable"}})
        req = urllib.request.Request(url, json.dumps(body["payload"]).encode(),
                                     {"Authorization": "Bearer " + key, "Content-Type": "application/json",
                                      "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                self._send(r.status, json.loads(r.read() or b"{}"))
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                data = json.loads(raw)
            except ValueError:
                data = {"error": {"message": raw.decode("utf-8", "replace")[:2000] or f"HTTP {e.code}"}}
            self._send(e.code, data)
        except Exception as e:
            self._send(502, {"error": {"message": f"could not reach the AI provider: {e}"}})

    def do_POST(self):
        if not self._allowed():
            return
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            return self._send(413, {"ok": False, "error": "request too large"})
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"ok": False, "error": "body must be JSON"})
        w = self.server.worker
        if self.path == "/run":
            code = body.get("code") or ""
            timeout = min(float(body.get("timeout") or 300), 900)
            self._send(200, w.call(lambda: w.run(code, bool(body.get("fresh"))), "code cell", timeout))
        elif self.path == "/capture":
            views = [v for v in (body.get("views") or ["isometric"]) if isinstance(v, str)][:4]
            self._send(200, w.call(lambda: w.capture(views), "view capture", 90))
        elif self.path == "/llm":
            self._llm(body)
        elif self.path == "/docs":
            q = str(body.get("query") or "")[:200]
            self._send(200, w.call(lambda: w.docs(q), "API reference search", 120))
        elif self.path == "/files":
            self._send(200, {"ok": True, **w.files(float(body.get("since") or 0))})
        elif self.path == "/screen":
            self._screen()
        else:
            self._send(404, {"ok": False, "error": "unknown endpoint"})


class ExclusiveServer(ThreadingHTTPServer):
    """On Windows SO_REUSEADDR lets a second connector bind the same port and silently split requests; forbid that."""
    allow_reuse_address = False

    def server_bind(self):
        import socket
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    ap = argparse.ArgumentParser(description="CAD Connector for the CAD Automation web page")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--token", default=os.environ.get("CAD_CONNECTOR_TOKEN") or secrets.token_hex(4).upper())
    ap.add_argument("--workdir", default=os.path.join(os.path.expanduser("~"), "Documents", "CAD Automation"))
    a = ap.parse_args()
    os.makedirs(a.workdir, exist_ok=True)
    try:
        srv = ExclusiveServer(("127.0.0.1", a.port), Handler)
    except OSError:
        sys.exit(f"Port {a.port} is already in use: another CAD Connector is probably running. "
                 f"Close it, or start this one with --port {a.port + 1}.")
    srv.token, srv.worker = a.token, Worker(a.workdir)
    print(f"CAD Connector {VERSION} listening on http://127.0.0.1:{a.port}")
    print(f"Pairing token: {a.token}")
    print(f"Work folder:   {a.workdir}")
    print("Paste the address and token into the CAD Automation page (Settings). Close this window to stop.")
    sys.stdout.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
