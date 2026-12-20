#!/usr/bin/env python3
"""Offline stand-in for a Nexus PyPI group proxy, for the CVE tasks.

Serves the layout the case locks record, from local files only (never PyPI):

  /repository/pypi-group/simple/<name>/                    PEP 503 page
  /repository/pypi-group/packages/<name>/<version>/<file>  the file

A project or file that is not in --wheels is a 404, so a missing wheel fails loudly instead
of reaching the network. There is no pass-through.

  python3 serve_index.py --wheels <dir> [--host 127.0.0.1] [--port 8081]
"""
from __future__ import annotations

import argparse
import hashlib
import html
import re
import sys
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PREFIX = "/repository/pypi-group"


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def split_filename(fn: str):
    """(project, version) from a wheel or sdist filename."""
    if fn.endswith(".whl"):
        name, ver = fn.split("-")[:2]
        return norm(name), ver
    stem = re.sub(r"\.(tar\.gz|zip|tar\.bz2|tgz)$", "", fn)
    name, ver = stem.rsplit("-", 1)
    return norm(name), ver


def requires_python(path: Path) -> str | None:
    if path.suffix != ".whl":
        return None
    with zipfile.ZipFile(path) as z:
        meta = next((n for n in z.namelist() if n.endswith(".dist-info/METADATA")), None)
        if meta:
            for line in z.read(meta).decode().splitlines():
                if line.startswith("Requires-Python:"):
                    return line.split(":", 1)[1].strip()
    return None


def scan(wheels: Path) -> dict[str, list[dict]]:
    projects: dict[str, list[dict]] = {}
    for f in sorted(wheels.iterdir()):
        if not f.is_file() or not f.name.endswith((".whl", ".tar.gz", ".zip")):
            continue
        name, ver = split_filename(f.name)
        projects.setdefault(name, []).append({
            "filename": f.name, "version": ver, "path": f,
            "sha256": hashlib.sha256(f.read_bytes()).hexdigest(),
            "requires_python": requires_python(f)})
    return projects


def handler_for(projects: dict[str, list[dict]]):
    class H(BaseHTTPRequestHandler):
        head = False

        def log_message(self, *a):
            pass

        def send(self, code, body: bytes, ctype="text/html; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not self.head:
                self.wfile.write(body)

        def do_HEAD(self):  # uv probes wheels with HEAD
            self.head = True
            self.do_GET()

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/healthz":
                return self.send(200, b"ok", "text/plain")
            m = re.fullmatch(PREFIX + r"/simple/([^/]+)/?", path)
            if m:
                files = projects.get(norm(m.group(1)))
                if not files:
                    return self.send(404, b"not found")
                links = []
                for f in files:
                    href = f"{PREFIX}/packages/{norm(m.group(1))}/{f['version']}/{f['filename']}#sha256={f['sha256']}"
                    rp = f' data-requires-python="{html.escape(f["requires_python"])}"' if f["requires_python"] else ""
                    links.append(f'<a href="{href}"{rp}>{html.escape(f["filename"])}</a><br/>')
                return self.send(200, ("<!DOCTYPE html><html><body>\n" + "\n".join(links) + "\n</body></html>\n").encode())
            m = re.fullmatch(PREFIX + r"/packages/([^/]+)/([^/]+)/([^/]+)", path)
            if m:
                for f in projects.get(norm(m.group(1)), []):
                    if f["filename"] == m.group(3):
                        return self.send(200, f["path"].read_bytes(), "application/octet-stream")
            self.send(404, b"not found")
    return H


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--wheels", type=Path, required=True)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8081)
    args = ap.parse_args()
    projects = scan(args.wheels)
    if not projects:
        sys.exit(f"no wheels under {args.wheels}")
    srv = ThreadingHTTPServer((args.host, args.port), handler_for(projects))
    print(f"serving {sum(len(v) for v in projects.values())} files ({len(projects)} projects) from "
          f"{args.wheels} on http://{args.host}:{args.port}{PREFIX}/simple", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
