#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
cat > "$APP_DIR/env_expand/expand.py" <<'PY'
"""Expand shell-style variable references in config templates."""

from __future__ import annotations

import re
from typing import Mapping

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class UnsetVariableError(KeyError):
    pass


def _lookup(name: str, env: Mapping[str, str], strict: bool) -> str:
    if name in env:
        return env[name]
    if strict:
        raise UnsetVariableError(name)
    return ""


def _matching_brace(s: str, start: int) -> int:
    depth = 1
    i = start
    while i < len(s):
        if s.startswith("${", i):
            depth += 1
            i += 2
            continue
        if s[i] == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("unterminated ${")


def expand(template: str, env: Mapping[str, str], strict: bool = False) -> str:
    out: list[str] = []
    i = 0
    while i < len(template):
        c = template[i]
        if c != "$":
            out.append(c)
            i += 1
            continue
        nxt = template[i + 1:i + 2]
        if nxt == "$":
            out.append("$")
            i += 2
        elif nxt == "{":
            end = _matching_brace(template, i + 2)
            inner = template[i + 2:end]
            m = _NAME.match(inner)
            if not m:
                raise ValueError(f"bad reference ${{{inner}}}")
            name, rest = m.group(0), inner[m.end():]
            if rest.startswith(":-"):
                val = env.get(name)
                out.append(val if val else expand(rest[2:], env, strict))
            elif rest.startswith("-"):
                out.append(env[name] if name in env else expand(rest[1:], env, strict))
            elif rest == "":
                out.append(_lookup(name, env, strict))
            else:
                raise ValueError(f"unsupported expansion ${{{inner}}}")
            i = end + 1
        else:
            m = _NAME.match(template, i + 1)
            if m:
                out.append(_lookup(m.group(0), env, strict))
                i = m.end()
            else:
                out.append("$")
                i += 1
    return "".join(out)
PY
