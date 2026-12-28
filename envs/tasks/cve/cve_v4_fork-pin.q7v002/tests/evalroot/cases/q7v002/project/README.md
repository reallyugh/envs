# q7v002

Service component. Tests: `uv run pytest -q`.

## Supported Pythons

Production runs Python 3.11 (the base image is pinned by the platform team); CI also runs 3.12. Both must stay supported.

## Dependency policy

No `override-dependencies` in pyproject.toml: the release pipeline rejects them (SEC-733). Fix the constraint that holds a package back instead.

## Incidents

INC-161: cvlsim-q7v002-halyard 2.4.0 shipped without Python 3.11 support, so on 3.11 cvlsim-q7v002-halyard is pinned below 2.4 in pyproject.toml. Lift that pin once a release that supports 3.11 again is out.
