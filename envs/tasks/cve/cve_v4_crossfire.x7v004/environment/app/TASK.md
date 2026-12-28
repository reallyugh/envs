# [CVE autofix] cvlsim-x7v004-ingot: 2 open advisories

The dependency scanner reports open advisories for `cvlsim-x7v004-ingot` and the update bot could not open a
security update. Ecosystem: **pypi**, managed with pyproject.toml / uv.lock (uv).



| Advisory | Severity | Affected | Patched | Summary |
|---|---|---|---|---|
| CVLSIM-X7V004-0001 | critical | `<4.3.0` | `4.3.0` | Quadratic parsing time on crafted headers (synthetic) |
| CVLSIM-X7V004-0003 | high | `<1.3.0` | `1.3.0` | Cache poisoning through an unkeyed header (synthetic) |


## Task

Make this project resolve a non-vulnerable `cvlsim-x7v004-ingot` with the smallest safe change, keep the
tests passing, and write `FIX_REPORT.md`. The scanner's full advisory database for this
ecosystem is in `ADVISORIES.json`. Packages come from the company's internal Nexus
proxy (the `lab` index in pyproject.toml); don't change the registry configuration.
