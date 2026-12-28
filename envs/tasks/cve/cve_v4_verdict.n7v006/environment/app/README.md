# n7v006

Service component. Tests: `uv run pytest -q`.

## Owners

Maintained by the payments platform team. Dependency changes need one reviewer.

## Dependency policy

`cvlsim-n7v006-umbra` must stay on 2.x: the settlement integration is certified against the 2.x API and 3.x needs a vendor re-certification (SEC-886). Newer 2.x releases are fine.

## Dependency policy

No `override-dependencies` in pyproject.toml: the release pipeline rejects them (SEC-394). Fix the constraint that holds a package back instead.
