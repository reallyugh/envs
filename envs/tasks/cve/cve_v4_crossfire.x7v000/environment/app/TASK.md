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
