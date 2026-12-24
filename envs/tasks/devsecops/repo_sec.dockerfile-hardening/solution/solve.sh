#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/dockaudit/audit.py")"
cat > "$APP_DIR/dockaudit/audit.py" <<'PYEOF'
"""Lint Dockerfiles for insecure configuration."""

import re

SECRET = re.compile(r"PASSWORD|SECRET|TOKEN|API_KEY", re.I)
ROOT = {"root", "0", "root:root", "0:0"}


def _instructions(text):
    out = []
    buf = None
    start = 0
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if buf is None:
            if not line or line.startswith("#"):
                continue
            start = no
            buf = ""
        elif not line or line.startswith("#"):
            continue
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        buf += line
        parts = buf.split(None, 1)
        if parts:
            out.append((start, parts[0].upper(), parts[1] if len(parts) > 1 else ""))
        buf = None
    if buf:
        parts = buf.split(None, 1)
        if parts:
            out.append((start, parts[0].upper(), parts[1] if len(parts) > 1 else ""))
    return out


def _bad_image(args, stages):
    tokens = [t for t in args.split() if not t.startswith("--")]
    if not tokens:
        return False
    image = tokens[0]
    if image.lower() == "scratch" or image.lower() in stages:
        return False
    if "@" in image:
        return False
    last = image.rsplit("/", 1)[-1]
    if ":" not in last:
        return True
    return last.rsplit(":", 1)[1] == "latest"


def _secret_assignment(args):
    if "=" in args.split(None, 1)[0]:
        for tok in args.split():
            if "=" in tok:
                name, value = tok.split("=", 1)
                if SECRET.search(name):
                    return True
        return False
    parts = args.split(None, 1)
    return len(parts) == 2 and bool(SECRET.search(parts[0]))


def audit(text):
    findings = []
    stages = set()
    final_user = None
    in_final = False
    insts = _instructions(text)
    from_idx = [i for i, (_, inst, _) in enumerate(insts) if inst == "FROM"]
    last_from = from_idx[-1] if from_idx else -1
    for i, (no, inst, args) in enumerate(insts):
        if inst == "FROM":
            if _bad_image(args, stages):
                findings.append((no, "DH004"))
            m = re.search(r"\sAS\s+(\S+)\s*$", " " + args, re.I)
            if m:
                stages.add(m.group(1).lower())
            in_final = i == last_from
        elif inst == "USER":
            if in_final:
                final_user = (no, args.strip())
        elif inst == "ADD":
            srcs = [t for t in args.split() if not t.startswith("--")]
            if srcs and re.match(r"https?://", srcs[0], re.I):
                findings.append((no, "DH002"))
        elif inst in ("ENV", "ARG") and args.strip():
            if _secret_assignment(args.strip()):
                findings.append((no, "DH003"))
    if final_user is None:
        findings.append((0, "DH001"))
    elif final_user[1] in ROOT:
        findings.append((final_user[0], "DH001"))
    return sorted(findings)


def harden(text, user="app"):
    if any(rule == "DH001" for _, rule in audit(text)):
        return text.rstrip("\n") + "\nUSER " + user + "\n"
    return text
PYEOF
