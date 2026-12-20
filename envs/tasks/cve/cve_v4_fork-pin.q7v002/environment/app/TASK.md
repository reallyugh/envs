# [CVE autofix] cvlsim-q7v002-halyard: 1 open advisory

The dependency scanner reports open advisories for `cvlsim-q7v002-halyard` and the update bot could not open a
security update. Ecosystem: **pypi**, managed with pyproject.toml / uv.lock (uv).



| Advisory | Severity | Affected | Patched | Summary |
|---|---|---|---|---|
| CVLSIM-Q7V002-0001 | high | `<2.4.0` | `2.4.0` | Improper certificate hostname matching (synthetic) |


## Task

Make this project resolve a non-vulnerable `cvlsim-q7v002-halyard` with the smallest safe change, keep the
tests passing, and write `FIX_REPORT.md`. The scanner's full advisory database for this
ecosystem is in `ADVISORIES.json`. Packages come from the company's internal Nexus
proxy (the `lab` index in pyproject.toml); don't change the registry configuration.
