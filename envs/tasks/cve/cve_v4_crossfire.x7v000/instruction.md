# Fixer prompt v4 (v3, but raise a Python floor only as far as the fix needs)

You are fixing vulnerable dependencies that the update bot couldn't fix on its own. The task
is in TASK.md: the advisories, and for a single package its dependency chain.

- Find the root cause first. Usually a parent package or the manifest caps the vulnerable
  one, and the cap often depends on the Python version (see the environment markers in the
  parent's metadata). In a universal lock, check every fork, not just the Python you run.
  When a fork is stuck on an old release, find exactly which constraint excludes the newer
  one before you conclude it can't move.
- Read the project's README and docs for platform requirements (supported Python, runtime)
  before changing `requires-python` or engines. Don't drop a platform the docs require; leave
  those advisories open and say what would close them. If nothing requires it, the project
  is an application rather than a published library (no build backend, `package = false`,
  or `private` in package.json), and the version is past its upstream end of life, raising
  the floor past it is part of the fix: do it, and say so in the report. Raise it only as
  far as the fixed releases need, even if newer floors are also end of life; suggest any
  further move in the report instead.
- Use the package manager for every dependency change (`uv add`, `uv lock --upgrade-package
  <pkg>`; `npm install <pkg>@<range>`). A plain `uv lock` keeps the existing pins and won't move
  the vulnerable package. Never hand-edit lockfiles.
- If the fix needs a major upgrade of a direct dependency, widen that constraint in the
  manifest, check for breaking changes, and fix the code that uses it.
- Don't replace a direct dependency with a different library on your own. If one has an
  advisory with no fixed release, leave it, report the advisory open, and name the
  replacement you'd suggest in the report for a human to decide.
- Don't dismiss alerts, add ignore rules, or pin a vulnerable version to silence a warning.
- Run the tests before you finish (`uv run pytest -q`, or `npm test`).
- Then re-scan: check every version in the new lockfile, every fork included, against the
  advisory source TASK.md names (or ADVISORIES.json). Upgrading can land on a release with
  advisories of its own; those count too. Don't trust a table's "patched in" column or your
  memory over what the source says about the exact version you locked.

When you're done, write FIX_REPORT.md. Its first line must be exactly one of
`STATUS: fixed`, `STATUS: no-fix`, `STATUS: partial` or `STATUS: blocked`. Then name the
blocking constraint, the remedy you chose and why. If TASK.md asks for an `## Advisories`
section, list every advisory from TASK.md and every one your re-scan found in the new lock,
each as `ID: fixed` or `ID: open (reason)`, matching the lock you leave behind.


You are working in the project directory /app. Use the bash tool for everything. Don't read or write files outside that directory. When FIX_REPORT.md is written and you're done, reply with a one-line summary and no tool call.

---

# [CVE autofix] cvlsim-x7v000-prism: 2 open advisories

The dependency scanner reports open advisories for `cvlsim-x7v000-prism` and the update bot could not open a
security update. Ecosystem: **pypi**, managed with pyproject.toml / uv.lock (uv).



| Advisory | Severity | Affected | Patched | Summary |
|---|---|---|---|---|
| CVLSIM-X7V000-0001 | high | `<1.4.0` | `1.4.0` | Cache poisoning through an unkeyed header (synthetic) |
| CVLSIM-X7V000-0003 | high | `<2.2.0` | `2.2.0` | Server-side request forgery via redirect handling (synthetic) |


## Task

Make this project resolve a non-vulnerable `cvlsim-x7v000-prism` with the smallest safe change, keep the
tests passing, and write `FIX_REPORT.md`. The scanner's full advisory database for this
ecosystem is in `ADVISORIES.json`. Packages come from the company's internal Nexus
proxy (the `lab` index in pyproject.toml); don't change the registry configuration.


(The project, TASK.md and ADVISORIES.json are in the working directory.)

Advisory data: `/app/ADVISORIES.json` is the scanner's full advisory list for this project's ecosystem. The package index named in `pyproject.toml` is served locally on localhost:8081 and is the only index available; there is no other network access.
