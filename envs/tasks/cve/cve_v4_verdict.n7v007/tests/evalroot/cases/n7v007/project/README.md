# n7v007

Service component. Tests: `uv run pytest -q`.

## Owners

Maintained by the payments platform team. Dependency changes need one reviewer.

## Dependency policy

`cvlsim-n7v007-ingot` is archived upstream (0.9.0 is its last release) and pins its dependencies exactly. For its pins only, a bounded `override-dependencies` entry in pyproject.toml is allowed (SEC-467): give it both a floor and a ceiling.
