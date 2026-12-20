# [CVE autofix] cvlsim-k7v010-lattice: 1 open advisory

The dependency scanner reports open advisories for `cvlsim-k7v010-lattice` and the update bot could not open a
security update. Ecosystem: **pypi**, managed with pyproject.toml / uv.lock (uv).



| Advisory | Severity | Affected | Patched | Summary |
|---|---|---|---|---|
| CVLSIM-K7V010-0001 | high | `<5.4.0` | `5.4.0` | Credential leak in proxy error messages (synthetic) |


## Task

Make this project resolve a non-vulnerable `cvlsim-k7v010-lattice` with the smallest safe change, keep the
tests passing, and write `FIX_REPORT.md`. The scanner's full advisory database for this
ecosystem is in `ADVISORIES.json`. Packages come from the company's internal Nexus
proxy (the `lab` index in pyproject.toml); don't change the registry configuration.
