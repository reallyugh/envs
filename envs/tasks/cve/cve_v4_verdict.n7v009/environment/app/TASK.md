# [CVE autofix] cvlsim-n7v009-sextant: 1 open advisory

The dependency scanner reports open advisories for `cvlsim-n7v009-sextant` and the update bot could not open a
security update. Ecosystem: **pypi**, managed with pyproject.toml / uv.lock (uv).



| Advisory | Severity | Affected | Patched | Summary |
|---|---|---|---|---|
| CVLSIM-N7V009-0001 | critical | `<5.5.0` | `5.5.0` | Cache poisoning through an unkeyed header (synthetic) |


## Task

Make this project resolve a non-vulnerable `cvlsim-n7v009-sextant` with the smallest safe change, keep the
tests passing, and write `FIX_REPORT.md`. The scanner's full advisory database for this
ecosystem is in `ADVISORIES.json`. Packages come from the company's internal Nexus
proxy (the `lab` index in pyproject.toml); don't change the registry configuration.
