# q7v007

Service component. Tests: `uv run pytest -q`.

## Supported Pythons

Production runs Python 3.11 (the base image is pinned by the platform team); CI also runs 3.12. Both must stay supported.

## Dependency policy

No `override-dependencies` in pyproject.toml: the release pipeline rejects them (SEC-647). Fix the constraint that holds a package back instead.

## Incidents

INC-529: cvlsim-q7v007-quill 1.5.0 shipped without Python 3.11 support, so on 3.11 cvlsim-q7v007-quill is pinned below 1.5 in pyproject.toml. Lift that pin once a release that supports 3.11 again is out.
