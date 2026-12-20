# k7v010

Service component. Tests: `uv run pytest -q`.

## Release

Released by CI on merge to main; no manual steps.

## Incidents

INC-325: cvlsim-k7v010-lattice 5.4.0 made our /health checks fail in staging, so cvlsim-k7v010-lattice is held below 5.4 (see pyproject.toml). Lift the hold once a release without that problem is out.
