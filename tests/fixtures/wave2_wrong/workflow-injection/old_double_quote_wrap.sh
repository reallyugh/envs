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

            def repl(m):
                expr = m.group(1).strip()
                if expr not in UNTRUSTED:
                    return m.group(0)
                name = _env_name(expr)
                added[name] = "${{ " + expr + " }}"
                return '"${' + name + '}"'

            new_run = EXPR.sub(repl, run)
            if added:
                env = dict(step.get("env") or {})
                env.update(added)
                step["env"] = env
                step["run"] = new_run
    return out
PYEOF
