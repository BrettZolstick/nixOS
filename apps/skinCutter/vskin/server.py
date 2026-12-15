"""Tiny HTTP server for the vinyl-skin app (Python standard library only).

    python -m vskin.server --host 0.0.0.0 --port 8460

The whole UI is one HTML response (CSS + JS inlined, gzipped once at start).
Heavy lifting (grid flattening, edge snapping, offsets, DXF) runs here.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
import re
import threading
import time
import traceback
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .engine import Project
from .export import offset_shapes, to_dxf
from .grid import GridError

STATIC = Path(__file__).resolve().parent.parent / "static"
MAX_BODY = 60 * 1024 * 1024
MAX_PROJECTS = 6

_projects: "OrderedDict[str, Project]" = OrderedDict()
_plock = threading.Lock()


def _store(p: Project):
    with _plock:
        _projects[p.id] = p
        _projects.move_to_end(p.id)
        while len(_projects) > MAX_PROJECTS:
            _projects.popitem(last=False)


def _get(pid: str) -> Project | None:
    with _plock:
        p = _projects.get(pid)
        if p is not None:
            _projects.move_to_end(pid)
            p.touched = time.time()
        return p


def build_page() -> bytes:
    html = (STATIC / "index.html").read_text("utf-8")
    css = (STATIC / "app.css").read_text("utf-8")
    js = (STATIC / "app.js").read_text("utf-8")
    html = html.replace("<!--CSS-->", f"<style>{css}</style>").replace("<!--JS-->", f"<script>{js}</script>")
    return html.encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "vskin"
    page_raw = b""
    page_gz = b""
    dev = False

    # ----------------------------------------------------------- utilities
    def log_message(self, fmt, *args):  # quieter log
        if self.server.verbose:
            super().log_message(fmt, *args)

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None, compress: bool = True):
        gz = compress and len(body) > 2048 and "gzip" in (self.headers.get("Accept-Encoding") or "")
        if gz:
            body = gzip.compress(body, 5)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if gz:
            self.send_header("Content-Encoding", "gzip")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, separators=(",", ":")).encode(), "application/json",
                   {"Cache-Control": "no-store"})

    def _error(self, msg: str, code: int = 400):
        self._json({"error": msg}, code)

    def _read_body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("upload too large")
        return self.rfile.read(n) if n else b""

    def _project(self, pid: str):
        p = _get(pid)
        if p is None:
            self._json({"error": "This session expired on the server. Re-open it to continue.", "expired": True}, 410)
        return p

    # ---------------------------------------------------------------- GET
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.path.split("?")[0]
        try:
            if path in ("/", "/index.html"):
                if self.dev:
                    raw = build_page()
                    self._send(200, raw, "text/html; charset=utf-8", {"Cache-Control": "no-store"})
                    return
                if "gzip" in (self.headers.get("Accept-Encoding") or ""):
                    self._send(200, self.page_gz, "text/html; charset=utf-8",
                               {"Content-Encoding": "gzip", "Cache-Control": "no-cache"}, compress=False)
                else:
                    self._send(200, self.page_raw, "text/html; charset=utf-8", {"Cache-Control": "no-cache"},
                               compress=False)
                return
            if path == "/favicon.svg" or path == "/favicon.ico":
                svg = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect x="4" y="7" width="24" '
                       b'height="18" rx="4" fill="none" stroke="#ff4f8b" stroke-width="3" stroke-dasharray="5 3"/></svg>')
                self._send(200, svg, "image/svg+xml", {"Cache-Control": "max-age=604800"})
                return
            m = re.fullmatch(r"/api/img/([0-9a-f]+)/(flat\.jpg|edges\.png|clean\.jpg)", path)
            if m:
                p = self._project(m.group(1))
                if p is None:
                    return
                kind = m.group(2)
                if kind == "flat.jpg":
                    body, ctype = p.flat_jpeg, "image/jpeg"
                elif kind == "edges.png":
                    body, ctype = p.edges_png(), "image/png"
                else:
                    body, ctype = p.clean_jpeg(), "image/jpeg"
                self._send(200, body, ctype, {"Cache-Control": "private, max-age=86400"}, compress=False)
                return
            if path == "/api/health":
                self._json({"ok": True, "projects": len(_projects)})
                return
            self._error("not found", 404)
        except Exception as e:  # pragma: no cover - defensive
            traceback.print_exc()
            self._error(f"server error: {e}", 500)

    # --------------------------------------------------------------- POST
    def do_POST(self):
        path = self.path.split("?")[0]
        try:
            body = self._read_body()     # always consume the body (keep-alive safety)
            if path == "/api/process":
                data = body
                if not data:
                    return self._error("no image received")
                try:
                    p = Project.from_photo(data)
                except GridError as e:
                    return self._error(str(e), 422)
                _store(p)
                return self._json({"id": p.id, "meta": p.meta})

            m = re.fullmatch(r"/api/(detect|snap|pick)/([0-9a-f]+)", path)
            if m:
                p = self._project(m.group(2))
                if p is None:
                    return
                act = m.group(1)
                if act == "detect":
                    return self._json({"shapes": p.detect()})
                req = json.loads(body or b"{}")
                if act == "pick":
                    return self._json({"shapes": p.pick(float(req["x"]), float(req["y"]))})
                kind = req.get("kind")
                search = float(req.get("search", 5.0))
                if kind == "poly":
                    s = p.snap_polygon(req["pts"], search)
                elif kind == "circle":
                    s = p.snap_circle(float(req["cx"]), float(req["cy"]), float(req["r"]), search)
                else:
                    return self._error("unknown snap kind")
                return self._json({"shape": s})

            if path == "/api/offset":
                req = json.loads(body or b"{}")
                res = offset_shapes(req.get("shapes", []), float(req.get("global", 0)))
                return self._json({"results": res})

            if path == "/api/export":
                req = json.loads(body or b"{}")
                res = offset_shapes(req.get("shapes", []), float(req.get("global", 0)))
                try:
                    dxf = to_dxf(res)
                except ValueError as e:
                    return self._error(str(e))
                name = re.sub(r"[^A-Za-z0-9 _.-]", "", req.get("name") or "cut") or "cut"
                return self._send(200, dxf, "application/dxf",
                                  {"Content-Disposition": f'attachment; filename="{name}.dxf"', "Cache-Control": "no-store"})

            if path == "/api/open":
                req = json.loads(body or b"{}")
                if req.get("format") != "vskin":
                    return self._error("not a vinyl-skin project file")
                jpeg = base64.b64decode(req["image"])
                try:
                    p = Project.from_flat(jpeg, req["meta"])
                except (GridError, KeyError) as e:
                    return self._error(f"could not open project: {e}")
                _store(p)
                return self._json({"id": p.id, "meta": p.meta})

            self._error("not found", 404)
        except (ValueError, KeyError, json.JSONDecodeError) as e:
            self._error(f"bad request: {e}")
        except Exception as e:  # pragma: no cover
            traceback.print_exc()
            self._error(f"server error: {e}", 500)


def main():
    ap = argparse.ArgumentParser(description="Vinyl skin cut-path server")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8460)
    ap.add_argument("--dev", action="store_true", help="re-read static files on every page load")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    raw = build_page()
    Handler.page_raw = raw
    Handler.page_gz = gzip.compress(raw, 9)
    Handler.dev = a.dev
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.verbose = a.verbose
    srv.daemon_threads = True
    print(f"vinyl-skin: http://{a.host}:{a.port}  (page {len(raw) // 1024} KB, {len(Handler.page_gz) // 1024} KB gzipped)",
          flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
