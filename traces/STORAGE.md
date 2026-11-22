# Trace storage

Traces are compressed JSONL files in a folder tree that any tool can read with plain Python (`gzip` + `json`) and no code from this repo. The default store is a private Google Drive folder, `My Drive/demo-traces`, which is `/content/drive/MyDrive/demo-traces` on Colab. To give another coding assistant access later, share that folder or a copy of one run directory. Nothing in this repo shares anything.

## Layout

```
demo-traces/
  INDEX.jsonl                                  append-only, one line per run event
  <family>/<source>/<model>/<run-id>/
    manifest.json                              what the run is; sha256 of every file
    raw.jsonl.gz                               every trajectory, trajectory schema v1
    sft.jsonl.gz                               verified passes only, chat format (after the filter)
    rl.jsonl.gz                                token ids + rewards (filter --rl, Tinker SDK runs only)
    filter_report.json                         drop reasons, pass rate per task and family
    run.json                                   generator settings, estimate, errors
```

- `<family>` is `swe`, `k8s`, `sysadmin` or `docker`, or `mixed` when a run spans several families.
- `<source>` is `teacher` (SFT candidates) or `rollout` (policy samples for RL; scripted oracle replays land here too).
- `<model>` is the model id with `/` replaced by `__`, for example `deepseek-ai__DeepSeek-V4.1-Flash`.
- `<run-id>` is a UTC timestamp plus a random suffix, for example `20261122T164313Z-bca613`.

Write a run there with `--store-root`:

```bash
python -m traces.generate --family swe --provider tinker-oai --model Qwen/Qwen3-8B --n 2 \
  --store-root /content/drive/MyDrive/demo-traces            # --compress gzip (default) | zstd | none
python -m traces.filter /content/drive/MyDrive/demo-traces/swe/teacher/Qwen__Qwen3-8B/<run-id>
```

Without `--store-root`, the run goes to `--out`, which defaults to `traces/out/run`. You get the same files there, with no INDEX line.

**Compression.** gzip is the default because every language and tool reads it. While a run is going, each trajectory is appended as its own gzip member, so a crash loses at most the record being written. When the run ends, the file is rewritten as one gzip stream, which is the safest form for readers that only handle a single stream. `zstd` (`pip install zstandard`) gives smaller files, but readers need the zstandard package.

## manifest.json

```json
{
  "manifest_version": 1, "schema_version": 1,
  "run_id": "20261122T164313Z-bca613", "relpath": "sysadmin/rollout/scripted-oracle/20261122T164313Z-bca613",
  "created_at": "2026-11-22T16:43:13Z", "updated_at": "...", "git_sha": "0e085b7...",
  "model": "Qwen/Qwen3-8B", "provider": "tinker-oai", "source": "teacher", "families": ["swe"],
  "tasks": ["swe/repo_codec.canonical-json", "..."], "attempts_per_task": 2,
  "trajectories": 8, "passed": 5, "pass_rate": 0.625,
  "estimated_cost_usd": 0.21, "spend_cap_usd": 3.0, "temperature": 0.6, "compress": "gzip", "redactions": 0,
  "sft": {"kept": 5, "dropped": {"verifier_failed": 3}, "rl_rows": 0, "file": "sft.jsonl.gz"},
  "files": {"raw.jsonl.gz": {"sha256": "...", "bytes": 48213, "records": 8}, "sft.jsonl.gz": {"...": "..."}}
}
```

The `sft` section appears once the filter has run. `estimated_cost_usd` comes from Tinker list prices in `prices.json`, not from a bill.

## INDEX.jsonl

`INDEX.jsonl` has one JSON object per line, appended by `generate` (`"event": "generated"`) and again by `filter` (`"event": "filtered"`). Each line repeats the manifest's key fields: `run_id`, `relpath`, `model`, `provider`, `source`, `families`, `trajectories`, `passed`, `sft_kept`, `estimated_cost_usd` and `files` (name → sha256). For each `run_id`, the latest line wins. An agent can find every run from this one file, without listing Drive folders.

## Reading it from another assistant (no repo code)

```python
import gzip, hashlib, json, pathlib

root = pathlib.Path("/content/drive/MyDrive/demo-traces")          # or wherever the folder was shared/copied
runs = {}
for line in (root / "INDEX.jsonl").read_text().splitlines():
    r = json.loads(line); runs[r["run_id"]] = r                      # latest event per run

for r in runs.values():
    if r["source"] == "teacher" and r.get("sft_kept"):
        d = root / r["relpath"]
        m = json.loads((d / "manifest.json").read_text())
        f = d / "sft.jsonl.gz"
        assert hashlib.sha256(f.read_bytes()).hexdigest() == m["files"][f.name]["sha256"]
        for row in map(json.loads, gzip.open(f, "rt", encoding="utf-8")):
            row["messages"], row["tools"], row["meta"]               # OpenAI chat format + pi tool schemas
```

On the command line, `zcat raw.jsonl.gz | jq -c '{id, task: .task.id, passed: .verifier.passed}'` works too.

Record formats:
- `raw.jsonl.gz`: one trajectory per line, as defined in `traces/schema.py` and `traces/trajectory.schema.json`.
- `sft.jsonl.gz`: `{"messages", "tools", "meta"}`.
- `rl.jsonl.gz`: `{"task_id", "trajectory_id", "reward", "turns": [{"turn_index", "prompt_token_ids", "completion_token_ids", "logprobs"}]}`.

## Redaction

Every record passes through `traces.storage.Redactor` before it is written: raw trajectories, SFT and RL rows, and `run.json`.

- It replaces the values of any environment variables whose names contain KEY, TOKEN, SECRET, PASSWORD or CREDENTIAL, such as `TINKER_API_KEY`, `HF_TOKEN` and `GH_TOKEN`.
- It also replaces common credential shapes: OpenAI/Anthropic `sk-…`, `hf_…`, GitHub `ghp_…` and `github_pat_…`, AWS `AKIA…`, Slack `xox…`, Google `AIza…` and `ya29.…`, JWTs, PEM private keys, and `api_key=… / password: … / Authorization: Bearer …` values.
- Each match becomes `[REDACTED]`, and the count goes in `manifest.json`.

This catches mistakes, but it is not a guarantee. Keys are already kept out of the agent's shell in local mode, and the guard blocks reading `/proc/*/environ`. Look over a run before you share it outside your own accounts.
