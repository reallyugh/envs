# traces

Trajectory format, agent loop, Tinker/OpenAI-compatible clients, spend cap, generator and SFT filter.
Full docs, run instructions for Colima/kind/k3s and the cost-per-100-traces table are in [../envs/README.md](../envs/README.md).

- Schema: `schema.py` (dataclasses) and `trajectory.schema.json` (JSON Schema, draft 2020-12). One trajectory per line in `raw.jsonl.gz`. `schema_version` is 1.
- `examples/hand_written_k8s_image_pull.json` is **hand-written** to show the format. It is never training data, and the filter drops it.
- Quick start: `python -m traces.generate --family swe --provider tinker-oai --model Qwen/Qwen3-8B --n 2 --dry-run`, then run without `--dry-run`, then `python -m traces.filter <run-dir>`.
- Colab (SWE case, no Docker): `notebooks/colab_tinker_swe_traces.ipynb`.
- Storage (Drive folder layout, gzip, manifest, INDEX.jsonl, redaction, reading without repo code): [STORAGE.md](STORAGE.md).
