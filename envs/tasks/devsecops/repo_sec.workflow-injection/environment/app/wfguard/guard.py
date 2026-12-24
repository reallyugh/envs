"""Detect and fix script injection in GitHub Actions run steps."""

import re

UNTRUSTED = [
    "github.event.issue.title",
    "github.event.issue.body",
    "github.event.pull_request.title",
    "github.event.pull_request.body",
    "github.event.comment.body",
    "github.event.review.body",
]

EXPR = re.compile(r"\$\{\{ (.+?) \}\}")


def _env_name(expr):
    return "GH_" + expr.replace("github.event.", "").replace(".", "_").upper()


def find_injections(workflow):
    found = []
    for job_id, job in sorted(workflow.get("jobs", {}).items()):
        for i, step in enumerate(job.get("steps", [])):
            for field in ("run", "env"):
                text = str(step.get(field, ""))
                for m in EXPR.finditer(text):
                    if m.group(1) in UNTRUSTED:
                        found.append((job_id, i, m.group(1)))
    return found


def fix_workflow(workflow):
    for job in workflow.get("jobs", {}).values():
        for step in job.get("steps", []):
            run = step.get("run")
            if not run:
                continue
            for m in EXPR.finditer(run):
                expr = m.group(1)
                if expr in UNTRUSTED:
                    name = _env_name(expr)
                    run = run.replace(m.group(0), "$" + name)
                    step["env"] = {name: m.group(0)}
            step["run"] = run
    return workflow
