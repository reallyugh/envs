# Trace viewer: PNG streams and videos of SFT teacher traces and RL rollouts

Pick a small, balanced subset of trajectories, render each one step by step, and save it as a
self-contained HTML viewer, one PNG per step, a contact sheet and a video, with a gallery page
over all of them. The point is to eyeball quality fast: does the teacher actually diagnose the
CrashLoopBackOff, or does the rollout just delete pods until it times out?

Everything runs locally. Nothing calls a model, an API or a cloud service.

## Quick start

```bash
pip install -r viewer/requirements.txt
python -m playwright install chromium          # once; skip it to use the Pillow renderer
brew install ffmpeg                            # or apt-get install ffmpeg; needed for video

# the hand-written examples in viewer/fixtures
python -m viewer.tracecap run --traces viewer/fixtures --workers 4
open viewer/out/index.html
```

Real traces: `*.jsonl`, `*.jsonl.gz` or `*.jsonl.zst` (one trajectory per line), `.json` files,
or a directory. Pointing at the trace store's root (`traces/STORAGE.md` layout) loads every run's
`raw.jsonl.gz`, skips the derived `sft`/`rl` files in those run folders and ignores
`manifest.json`, `run.json`, `filter_report.json` and `INDEX.jsonl`. Reading `.zst` needs
`pip install zstandard`.

```bash
# 2 per (category, source, outcome) bucket, e.g. k8s/teacher/pass, k8s/rollout/fail ...
python -m viewer.tracecap run --traces runs/traces --per-cell 2 --workers 4

# failing k8s + docker rollouts only, teacher/rollout pairs on the same task first
python -m viewer.tracecap run --traces runs/traces --category k8s --category docker \
    --source rollout --outcome fail --pair-by-task

# just list what would be picked
python -m viewer.tracecap sample --traces runs/traces --per-cell 1
```

Inside the viewer: ← → step, space plays, `a` shows every step, `?step=7` deep-links.

## What you get

```
viewer/out/
  index.html                  gallery: grouped by task, filter by category / source / outcome
  manifest.json
  <trace id>/
    index.html                step viewer (self-contained, open from disk)
    trace.json                normalized, redacted trace
    frames/0001.png ...       one 1280x800 PNG per step
    contact.png               every step on one sheet
    thumb.png                 final step, for the gallery
    video.mp4 / video.webm    the steps as a video, each held for a time based on its length
```

`viewer/out/` is git-ignored.

## Options worth knowing

| Flag | Default | Notes |
|---|---|---|
| `--renderer auto\|playwright\|pil` | `auto` | `auto` uses Playwright when Chromium launches, else Pillow. |
| `--video frames\|recorded` | `frames` | `frames` encodes the PNG stream with ffmpeg (fast, exact timing). `recorded` uses Playwright's own screen recording, in real time. |
| `--workers N` | 1 | Parallel processes, each with its own browser. |
| `--per-cell N`, `--max N`, `--seed` | 2, none, 0 | Sampling. Same corpus + seed gives the same subset. |
| `--all` | off | Skip sampling. |
| `--no-capture` | off | Only write viewer pages + gallery. |
| `--no-webm` | off | mp4 only; quicker. |

## Input formats

Detected automatically (`tracecap/adapter.py`):

1. **Trajectory schema v1** from the traces branch (`traces/schema.py`, `schema_version: 1`).
   Read from `steps`, so exit codes, durations, truncation, guard blocks (`blocked_by`) and the
   k8s monitor's before/after snapshots all show.
2. **`ColabRolloutRecord`** dicts from `src/pi_coevolve/colab_sandbox.py`. The capture proxy
   doesn't record tool output, so these show calls and the verifier result only.
3. **`tracecap.v1`**: OpenAI `messages` + `meta` + `verifier` (see `SCHEMA.md`), handy for
   other harnesses.
4. A bare OpenAI `messages` list.

Edit and write tool calls (pi's `edit`/`write`, `str_replace_editor`, patches) are shown as
unified diffs. Adding a format is one `detect`/`convert` pair in `_ADAPTERS`.

## Redaction

Before anything is rendered, strings that look like credentials are replaced with
`[REDACTED]`: Hugging Face, Anthropic/OpenAI, GitHub, AWS and Slack tokens, bearer tokens and
`*_TOKEN= / *_SECRET= / *_PASSWORD= / *_API_KEY=` assignments. It's pattern-based, so look
before sharing a video outside your team.

## Fixtures

`viewer/fixtures/` holds **hand-written** example traces, not model output: swe, k8s,
sysadmin and docker; teacher and rollout; pass and fail; a guard-blocked read of `/tests`, a
fake token for redaction, k8s monitor snapshots, and one `ColabRolloutRecord`. They follow the
v1 schema with `model.provider = "hand_written"`, so the viewer badges them as examples.
Regenerate with `python viewer/fixtures/make_examples.py`.

## Tests

```bash
python -m pytest viewer/tests -q
```
