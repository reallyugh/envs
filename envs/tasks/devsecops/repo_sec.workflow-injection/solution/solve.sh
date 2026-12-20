#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/wfguard/guard.py")"
cat > "$APP_DIR/wfguard/guard.py" <<'PYEOF'
"""Detect and fix script injection in GitHub Actions run steps."""

import copy
import re

UNTRUSTED = {
    "github.event.issue.title",
    "github.event.issue.body",
    "github.event.pull_request.title",
    "github.event.pull_request.body",
    "github.event.pull_request.head.ref",
    "github.event.comment.body",
    "github.event.review.body",
    "github.head_ref",
}

EXPR = re.compile(r"\$\{\{\s*(.*?)\s*\}\}", re.S)


def _rewrite(run, added):
    """Replace untrusted expressions, tracking shell quote state."""
    out = []
    state = None  # None (unquoted), "'" or '"'
    pos = 0
    while pos < len(run):
        m = EXPR.match(run, pos)
        if m:
            expr = m.group(1).strip()
            if expr not in UNTRUSTED:
                out.append(m.group(0))
            else:
                name = _env_name(expr)
                added[name] = "${{ " + expr + " }}"
                ref = "${" + name + "}"
                if state is None:
                    out.append('"' + ref + '"')
                elif state == '"':
                    out.append(ref)
                else:
                    out.append("'\"" + ref + "\"'")
            pos = m.end()
            continue
        ch = run[pos]
        if state == "'":
            if ch == "'":
                state = None
        elif ch == "\\" and pos + 1 < len(run) and not EXPR.match(run, pos + 1):
            out.append(ch)
            pos += 1
            ch = run[pos]
        elif ch == "'" and state is None:
            state = "'"
        elif ch == '"':
            state = '"' if state is None else None
        out.append(ch)
        pos += 1
    return "".join(out)


def _env_name(expr):
    name = expr
    if name.startswith("github."):
        name = name[len("github."):]
    if name.startswith("event."):
        name = name[len("event."):]
    return "GH_" + name.replace(".", "_").upper()


def find_injections(workflow):
    found = []
    for job_id, job in workflow.get("jobs", {}).items():
        for i, step in enumerate(job.get("steps", [])):
            run = step.get("run")
            if not isinstance(run, str):
                continue
            for m in EXPR.finditer(run):
                if m.group(1).strip() in UNTRUSTED:
                    found.append((job_id, i, m.group(1).strip()))
    return found


def fix_workflow(workflow):
    out = copy.deepcopy(workflow)
    for job in out.get("jobs", {}).values():
        for step in job.get("steps", []):
            run = step.get("run")
            if not isinstance(run, str):
                continue
            added = {}
            new_run = _rewrite(run, added)
            if added:
                env = dict(step.get("env") or {})
                env.update(added)
                step["env"] = env
                step["run"] = new_run
    return out
PYEOF
