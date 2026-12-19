"""Provider-neutral compute types (docs/COMPUTE_ABSTRACTION.md): a job description, verified storage, a provider interface
and a cost guard. Nothing in this package launches anything by itself; a provider (scripts/nebius/provider.py) does, when a
launcher calls it."""
