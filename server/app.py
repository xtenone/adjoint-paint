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

STL projects (tools/project.py) live in projects/<name>/; for paint and
boxes their id is "stl.<name>" in place of <case>.

  GET  /api/projects                      {"projects": [{id, title}], "exportRoot": bool}
  POST /api/projects/<name>?title=...     create from the STL in the body
  GET  /api/projects/<name>/data          viewer data for the STL
  GET  /api/projects/<name>/settings      project.json
  PUT  /api/projects/<name>/settings
  GET  /api/projects/<name>/export.zip    the files for the user's case (download)
  POST /api/projects/<name>/export        write them to projects/<name>/export/ and,
                                          with {"destination": "<dir>"}, into that
                                          OpenFOAM case under --export-root

Standard library only.
Usage: app.py [--port 8500] [--root <repo dir>] [--export-root <dir>]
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
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import boxes as boxmodel  # noqa: E402
import project  # noqa: E402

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
    export_root = None

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _route(self):
        """(kind, case dir, sub) for /api/<kind>/<case>[/<sub>], or None."""
        m = re.fullmatch(r"/api/(paint|boxes)/(stl\.)?([^/?]+)(?:/(dynamicMeshDict))?", self.path.split("?")[0])
        if not m or not CASE_RE.fullmatch(m.group(3)):
            return None
        d = os.path.join(self.root, "projects" if m.group(2) else "cases", m.group(3))
        if not os.path.isdir(d) or (m.group(1) == "paint" and m.group(4)):
            return None
        return m.group(1), d, m.group(4)

    def _project(self):
        """(project dir, sub) for /api/projects/<name>[/<sub>], or None."""
        m = re.fullmatch(r"/api/projects/([^/?]+)(?:/(data|settings|export\.zip|export))?", self.path.split("?")[0])
        if not m or not project.NAME_RE.fullmatch(m.group(1)):
            return None
        return os.path.join(self.root, "projects", m.group(1)), m.group(2)

    def _projects(self):
        base = os.path.join(self.root, "projects")
        out = []
        for name in sorted(os.listdir(base)) if os.path.isdir(base) else []:
            d = os.path.join(base, name)
            if project.NAME_RE.fullmatch(name) and os.path.exists(os.path.join(d, "surface.stl")):
                try:
                    out.append({"id": "stl." + name, "title": project.settings(d)["title"]})
                except (ValueError, OSError):
                    pass
        return {"projects": out, "exportRoot": self.export_root is not None}

    def _destination(self, rel):
        """OpenFOAM case dir under --export-root, or raise ValueError."""
        if self.export_root is None:
            raise ValueError("the server was started without --export-root")
        if not isinstance(rel, str) or len(rel) > 300 or "\x00" in rel:
            raise ValueError("destination must be a path")
        dest = os.path.realpath(os.path.join(self.export_root, rel.strip().lstrip("/")))
        if dest != self.export_root and not dest.startswith(self.export_root + os.sep):
            raise ValueError("destination must lie inside the export root")
        if not project.is_case(dest):
            raise ValueError("destination is not an OpenFOAM case (no system/controlDict)")
        return dest

    def _get_project(self):
        r = self._project()
        if r is None or not os.path.isdir(r[0]) or r[1] in (None, "export"):
            return self._json(HTTPStatus.NOT_FOUND, {"error": "unknown project or path"})
        d, sub = r
        try:
            if sub == "data":
                return self._json(HTTPStatus.OK, project.viewer_data(d, os.path.basename(d)))
            if sub == "settings":
                return self._json(HTTPStatus.OK, project.settings(d))
            files, _ = project.export_files(d)
        except (ValueError, OSError, KeyError) as e:
            return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(e)})
        return self._bytes(project.zip_bytes(files), "application/zip", "%s-openfoam.zip" % os.path.basename(d))

    def _post_project(self):
        r = self._project()
        if r is None:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "unknown project or path"})
        d, sub = r
        if sub is None:     # create
            if os.path.exists(d):
                return self._json(HTTPStatus.CONFLICT, {"error": "a project with this name exists"})
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= project.MAX_STL_BYTES:
                return self._json(HTTPStatus.BAD_REQUEST, {"error": "STL must be 1 byte to %d MB"
                                                           % (project.MAX_STL_BYTES // 2**20)})
            data = self.rfile.read(length)
            q = parse_qs(urlparse(self.path).query)
            os.makedirs(os.path.dirname(d), exist_ok=True)
            try:
                project.create(d, data, (q.get("title") or [os.path.basename(d)])[0])
            except ValueError as e:
                return self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
            return self._json(HTTPStatus.OK, {"id": "stl." + os.path.basename(d)})
        if sub != "export" or not os.path.isdir(d):
            return self._json(HTTPStatus.NOT_FOUND, {"error": "unknown project or path"})
        try:
            payload = self._body() if int(self.headers.get("Content-Length") or 0) else {}
            dest = payload.get("destination") if isinstance(payload, dict) else None
            dest = self._destination(dest) if dest else None
            files, summary = project.export_files(d)
        except (ValueError, OSError, KeyError, json.JSONDecodeError) as e:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
        out = os.path.join(d, "export")
        os.makedirs(out, exist_ok=True)
        written = {"server": "projects/%s/export" % os.path.basename(d), "summary": summary,
                   "files": project.write_files(out, files)}
        if dest:
            written["destination"] = os.path.relpath(dest, self.export_root)
            written["destinationFiles"] = project.write_files(dest, files)
        return self._json(HTTPStatus.OK, written)

    def _json(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _text(self, text, filename):
        return self._bytes(text.encode(), "text/plain; charset=utf-8", filename)

    def _bytes(self, body, ctype, filename):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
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
        if self.path.split("?")[0] == "/api/projects":
            return self._json(HTTPStatus.OK, self._projects())
        if self.path.startswith("/api/projects/"):
            return self._get_project()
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
        p = self._project() if self.path.startswith("/api/projects/") else None
        if p is not None:
            d, sub = p
            if sub != "settings" or not os.path.isdir(d):
                return self._json(HTTPStatus.NOT_FOUND, {"error": "unknown project or path"})
            try:
                obj = project.validate_settings(self._body())
            except (ValueError, json.JSONDecodeError) as e:
                return self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
            write_atomic(d, "project.json", json.dumps(obj, indent=1))
            return self._json(HTTPStatus.OK, {"saved": True})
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
        if self.path.startswith("/api/projects/"):
            return self._post_project()
        r = self._route()
        if r is None or r[0] != "boxes" or not r[2] or not os.path.isdir(os.path.join(r[1], "constant")):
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
    ap.add_argument("--export-root", help="OpenFOAM cases under this directory can receive exports")
    args = ap.parse_args()
    Handler.root = os.path.abspath(args.root)
    if args.export_root:
        Handler.export_root = os.path.realpath(args.export_root)
    # Static files come from viewer/ only
    handler = functools.partial(Handler, directory=os.path.join(Handler.root, "viewer"))
    server = ThreadingHTTPServer(("0.0.0.0", args.port), handler)
    print("serving %s on :%d" % (Handler.root, args.port), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
