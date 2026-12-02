#!/usr/bin/env python3
"""Viewer server: static viewer + exported case data + paint storage.

  GET  /                       viewer (viewer/)
  GET  /data/...               exported case data (viewer/data/)
  GET  /api/paint/<case>       paint of a case (cases/<case>/paint.json), null if none
  PUT  /api/paint/<case>       store paint for a case
  GET  /api/boxes/<case>       morphing boxes (cases/<case>/boxes.json, else read
                               from constant/dynamicMeshDict)
  PUT  /api/boxes/<case>       store boxes.json
  GET  /api/boxes/<case>/dynamicMeshDict    the dictionary for the stored boxes
                               (download, nothing written)
  POST /api/boxes/<case>/dynamicMeshDict    write it to the case's constant/

Standard library only. Usage: app.py [--port 8500] [--root <repo dir>]
"""
import argparse
import functools
import json
import os
import re
import sys
import tempfile
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import boxes as boxmodel  # noqa: E402

CASE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
CHANNELS = ("allowed", "priority")
MAX_BODY = 4 * 1024 * 1024


def validate_paint(payload):
    """Return a clean paint dict or raise ValueError."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    n = payload.get("nPoints")
    if not isinstance(n, int) or not 0 < n <= 1_000_000:
        raise ValueError("nPoints must be a positive integer")
    patch = payload.get("patch")
    if not isinstance(patch, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", patch):
        raise ValueError("patch must be a patch name")
    channels = payload.get("channels")
    if not isinstance(channels, dict):
        raise ValueError("channels must be an object")
    clean = {}
    for name in CHANNELS:
        values = channels.get(name)
        if values is None:
            continue
        if not isinstance(values, list) or len(values) != n:
            raise ValueError("channel %s must have nPoints values" % name)
        row = []
        for v in values:
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= 1:
                raise ValueError("channel %s values must be numbers in [0, 1]" % name)
            row.append(round(float(v), 3))
        clean[name] = row
    return {"patch": patch, "nPoints": n, "channels": clean}


class Handler(SimpleHTTPRequestHandler):
    root = "."

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _route(self):
        """(kind, case dir, sub) for /api/<kind>/<case>[/<sub>], or None."""
        m = re.fullmatch(r"/api/(paint|boxes)/([^/?]+)(?:/(dynamicMeshDict))?", self.path.split("?")[0])
        if not m or not CASE_RE.fullmatch(m.group(2)):
            return None
        d = os.path.join(self.root, "cases", m.group(2))
        if not os.path.isdir(d) or (m.group(1) == "paint" and m.group(3)):
            return None
        return m.group(1), d, m.group(3)

    def _json(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _text(self, text, filename):
        body = text.encode()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Disposition", 'attachment; filename="%s"' % filename)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= MAX_BODY:
            raise ValueError("bad size")
        return json.loads(self.rfile.read(length))

    def do_GET(self):
        if not self.path.startswith("/api/"):
            return super().do_GET()
        r = self._route()
        if r is None:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "unknown case or path"})
        kind, d, sub = r
        if kind == "paint":
            path = os.path.join(d, "paint.json")
            if not os.path.exists(path):
                return self._json(HTTPStatus.OK, None)
            with open(path) as fh:
                return self._json(HTTPStatus.OK, json.load(fh))
        try:
            model = boxmodel.load(d)
        except (ValueError, OSError, KeyError) as e:
            return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(e)})
        if sub:
            return self._text(boxmodel.to_dynamic_mesh_dict(model), "dynamicMeshDict")
        source = "boxes.json" if os.path.exists(os.path.join(d, "boxes.json")) else "dynamicMeshDict"
        return self._json(HTTPStatus.OK, {"model": model, "source": source})

    def do_PUT(self):
        r = self._route()
        if r is None or r[2]:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "unknown case or path"})
        kind, d, _ = r
        try:
            payload = self._body()
            if kind == "paint":
                obj, name = validate_paint(payload), "paint.json"
            else:
                obj, name = boxmodel.validate(payload), "boxes.json"
        except (ValueError, json.JSONDecodeError) as e:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
        write_atomic(d, name, json.dumps(obj, separators=(",", ":") if kind == "paint" else (", ", ": "),
                                         indent=None if kind == "paint" else 1))
        return self._json(HTTPStatus.OK, {"saved": True})

    def do_POST(self):
        r = self._route()
        if r is None or r[0] != "boxes" or not r[2]:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "unknown case or path"})
        d = r[1]
        if not os.path.exists(os.path.join(d, "boxes.json")):
            return self._json(HTTPStatus.CONFLICT, {"error": "save the boxes first"})
        try:
            text = boxmodel.to_dynamic_mesh_dict(boxmodel.load(d))
        except (ValueError, OSError) as e:
            return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(e)})
        write_atomic(os.path.join(d, "constant"), "dynamicMeshDict", text)
        return self._json(HTTPStatus.OK, {"written": "cases/%s/constant/dynamicMeshDict" % os.path.basename(d)})


def write_atomic(directory, name, text):
    """Never leave a half-written file behind."""
    fd, tmp = tempfile.mkstemp(dir=directory, prefix="." + name + "-")
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, os.path.join(directory, name))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8500)
    ap.add_argument("--root", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    args = ap.parse_args()
    Handler.root = os.path.abspath(args.root)
    # Static files come from viewer/ only
    handler = functools.partial(Handler, directory=os.path.join(Handler.root, "viewer"))
    server = ThreadingHTTPServer(("0.0.0.0", args.port), handler)
    print("serving %s on :%d" % (Handler.root, args.port), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
