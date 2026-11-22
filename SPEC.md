# SPEC: Port the Pi coevolution pipeline to a hosted training API (Inkling 2 Mini on Tinker; Baseten Loops as an option)

Status: draft. This document is the build spec for moving the RL loop in this repo off local
vLLM + Colab QLoRA and onto a hosted LoRA training/sampling API, and for fixing the nine open
findings from the Copilot review of PR #1. The primary RL target is Inkling 2 Mini on Tinker, and
Qwen3.8-27B is the baseline it is measured against (section 1.2). The Copilot fixes are in PR #5;
the Tinker backend, the Inkling shim and their tests are on branch `claude/inkling-tinker-port`,
stacked on PR #5. Nothing has run against a hosted service yet.

Docs read on 2026-11-22 (re-check before building; hosted model lists change often):

- Tinker model lineup: https://tinker-docs.thinkingmachines.ai/model-lineup
- Tinker training and sampling: https://tinker-docs.thinkingmachines.ai/training-sampling
- Tinker SamplingClient reference: https://tinker-docs.thinkingmachines.ai/api-reference/samplingclient
- Tinker losses: https://tinker-docs.thinkingmachines.ai/losses
- Baseten Loops SDK reference: https://docs.baseten.co/reference/sdk/loops
- Baseten Loops supported models: https://docs.baseten.co/loops/supported-models.md
- Inkling 2 Mini: https://thinkingmachines.ai/news/inkling-2-mini/
- Introducing Inkling: https://thinkingmachines.ai/news/introducing-inkling/
- Inkling-Small model card: https://huggingface.co/thinkingmachines/Inkling-Small
- Qwen3.6-27B model card: https://huggingface.co/Qwen/Qwen3.6-27B
- Qwen3.6-35B-A3B release post: https://www.alibabacloud.com/blog/qwen3-6-35b-a3b-agentic-coding-power-now-open-to-all_603043
- tml-renderers (Inkling chat and tool-call rendering): https://tinker-docs.thinkingmachines.ai/cookbook/inkling/tml-renderers/
- Tinker cookbook, Inkling: https://tinker-docs.thinkingmachines.ai/cookbook/inkling/

---

## 1. Goal and scope

### 1.1 Goal

Run the existing coevolution loop (qualify tasks, roll out Pi on the frontier, compute group
advantages, take a policy-gradient step on a LoRA adapter, repeat) with all GPU work on a hosted
API, so that no local GPU, Colab runtime or vLLM process is needed.

### 1.2 Targets

| Role | Service | Base model | Why |
|---|---|---|---|
| Primary RL target | Tinker | Inkling 2 Mini (exact Tinker model ID confirmed by `scripts/tinker_preflight.py`) | Best published SWE numbers in this size class, with Terminal-Bench measured in the pi harness this repo uses. 3.4B active parameters make it far cheaper per token to sample and train than a dense 27B, and it runs on Tinker credits. See 1.2.3. |
| Baseline | Local vLLM recipe (or Baseten Loops, dedicated, for a hosted comparison) | `Qwen/Qwen3.8-27B` | The model the existing recipe targets. Every Inkling result is compared against it on the same tasks and reward. |
| Fallback | Baseten Loops | `Qwen/Qwen3.6-27B` | Dense, same shape and tool-call format as Qwen3.8-27B. Used if Inkling 2 Mini fails the gates in 1.2.3 or 4.3. See 1.2.2. |
| Smoke and fast iteration | Baseten Loops | `Qwen/Qwen3.6-35B-A3B` | MoE with 3B active, and the only Qwen 3.x model Loops offers serverless. Not a training target. |

Qwen3-32B on Tinker was considered and rejected: it is the previous generation and too weak on
SWE-style work for this recipe.

#### 1.2.1 Candidates

Numbers are vendor-reported, from each model's own page, on different agent scaffolds. Use them
to rank, not to predict this pipeline's reward.

| Model | Platform | Type | SWE-bench Verified | SWE-bench Pro | Terminal-Bench | Source |
|---|---|---|---|---|---|---|
| Qwen3.8-27B (baseline) | Loops (dedicated) | 27B | 77.8% (bash only) | 73.8% (Pro v2 Hard) | 73.0% (v2.1) | Inkling 2 Mini post, comparison table |
| Inkling 2 Mini (primary) | Tinker | MoE, 26.4B total, 3.4B active, looped layers, ~20 GB | 79.2% (bash only) | 77.9% (Pro v2 Hard) | 71.6% (v2.1, in pi v0.83.0) | Inkling 2 Mini post |
| Inkling-Small | Tinker | MoE, 276B total, 12B active | 80.2% | 55.9% (public) | 64.7% (v2.1) | Inkling-Small model card |
| Inkling | Tinker | MoE, 975B total, 41B active | 77.6% | 54.3% (public) | 63.8% (v2.1) | Introducing Inkling post |
| Qwen3.6-27B | Loops (dedicated) | 27B dense (Gated DeltaNet + attention, no experts) | 77.2% | 53.5% | 59.3% (v2.0) | Qwen3.6-27B model card |
| Qwen3.6-35B-A3B | Loops (serverless and dedicated) | MoE, 35B total, 3B active | 73.4% | 49.5% | 51.5% (v2.0) | Qwen3.6-35B-A3B release post |
| Qwen3.5-27B | Loops (dedicated) | 27B | not checked | not checked | not checked | — |

#### 1.2.2 What an MoE primary costs, and why the fallback is dense

- **RL on MoE is touchier.** The router can pick different experts in the sampler than in the
  trainer for the same tokens, so importance ratios drift even when the weights have not changed.
  Inkling 2 Mini also runs its middle layers three times per token. The 4.3 logprob check is the
  gate for both, and it runs before the first training step of every fresh run.
- **LoRA support on experts varies by platform.** Whether adapters cover expert weights, shared
  experts only, or attention only differs between services, which changes what is being trained.
  Tinker does not document this for Inkling.
- **A dense fallback keeps the comparison clean.** Qwen3.6-27B has the same shape as the
  Qwen3.8-27B baseline, so if Inkling fails its gates, a gap in results still points at the model
  rather than the architecture or the platform.

Qwen3.6-35B-A3B stays in the plan for smoke runs of the Loops path, where cheap serverless sampling
matters more than a clean RL signal.

#### 1.2.3 Inkling 2 Mini as the primary target

Why it leads:

- Its published SWE-bench Verified and Pro numbers beat Qwen3.8-27B in the same table, and its
  Terminal-Bench number was measured in the pi harness.
- At 3.4B active parameters it is much cheaper per token to sample and train than a dense 27B.
  The rates quoted on 2026-11-22 for 64K context were $0.15 prefill, $0.50 sample and $0.75 train
  per 1M tokens, against $5.60 sample and $4.10 train for Qwen3.8-27B. Re-check them on Tinker's
  pricing page before a run.
- It trains on Tinker, where the project has credits, and needs no dedicated GPU deployment.
- Its loop count is fixed at three passes, so sampling and scoring use the same computation. The
  variable-loop research checkpoint (`thinkingmachines/TML-d24-varloop-research`) is not on Tinker
  and is out of scope.

Gates before the first training step (`scripts/tinker_preflight.py`, then 4.3):

1. It was released on 2026-11-20 and is not in the Tinker model-lineup doc or the cookbook's list
   of trainable Inkling models (Inkling-2-Small, Inkling, Inkling-Small). The launch post says it
   can be fine-tuned on Tinker. The preflight asks Tinker's capabilities endpoint, which needs no
   session, for the exact model ID and its `trainable` flag; put that ID in
   `configs/hosted_tinker_inkling2_mini.yaml`.
2. `scripts/tinker_preflight.py --check-lora` creates and closes a LoRA training client on it, with
   no tokens sampled or trained. Which weights the LoRA covers is still undocumented.
3. Its chat and tool-call format is its own. The shim renders and parses it only through
   tml-renderers' `Inkling2` renderer (section 3), never a hand-written parser. tml-renderers 0.4.2
   documents `Inkling2` for Inkling 2 Small; Mini is assumed to share it until the preflight's
   render check and the 4.3 check pass.
4. The 4.3 logprob agreement check passes on it.

If any gate fails, fall back to Qwen3.6-27B on Loops (1.2.2).

Notes that affect cost and planning:

- Qwen3.8-27B and Qwen3.6-27B on Loops are **dedicated only**, which bills GPU time while the run is active. The
  Loops reference warns that closing a Python client does not deactivate the run. Section 10
  requires an explicit teardown and a spend cap.
- Workspace access varies. Before the first run, query the Loops capabilities endpoint for
  `use_case=rl` and confirm `max_enabled_seq_len` for the chosen model is non-zero.
- The Loops client API uses the same class and method names as Tinker (`ServiceClient`,
  `create_lora_training_client`, `forward_backward`, `optim_step`, `save_state`,
  `save_weights_and_get_sampling_client`, `sample`). The Loops docs do not claim Tinker
  compatibility, so treat the shared names as convenient, not as a guarantee of identical
  semantics. Section 2 isolates every call behind one interface.

### 1.3 In scope

- A backend interface with Loops and Tinker implementations (section 2).
- A local OpenAI-compatible shim that Pi talks to, replacing the capture proxy's vLLM upstream (section 3).
- A written sampling and logprob contract (section 4).
- A real rollout sandbox (section 5).
- A training step built on the hosted loss functions (section 6).
- Correct resume of curriculum state (section 7).
- Packaging fix for the guard module (section 8).
- The log-window task contract fix (section 9).
- Acceptance tests and spend controls (section 10).

### 1.4 Out of scope

- The 2xGPU GCP / HF Jobs path (`scripts/launch_hf_job.py`, `scripts/train_async_grpo_pi.py`).
  Leave it in place but unmaintained; do not delete it in this work.
- New tasks beyond the four in `tasks/`.
- Merging adapters into BF16 weights (`src/pi_coevolve/merge.py`). Checkpoints are downloaded with
  the backend's `download_checkpoint` when needed.

### 1.5 What goes away

| Current piece | Fate |
|---|---|
| `scripts/serve_pi_vllm.sh`, vLLM launch/unload in `scripts/coevolve_loop.py` (`_start_vllm`) | Removed from the hosted path. Sampling goes through the backend. |
| `scripts/train_colab_qlora_grpo.py` (local PEFT + bitsandbytes training) | Replaced by `forward_backward` + `optim_step` on the backend. |
| Google Drive sync (`_sync_to_drive` in `scripts/coevolve_loop.py`) | Removed. Checkpoints live on the backend (`save_state`, `list_checkpoints`); local run state lives under `runs/`. |
| Colab notebook phase switching | Removed from the hosted path. The driver runs on any CPU machine that can run Docker. |
| `configs/pi_models.json` pointing at `localhost:8000` | Kept, but now points at the shim (section 3). |

---

## 2. Backend interface

### 2.1 Interface

Add `src/pi_coevolve/backends/base.py` with one protocol that every hosted call goes through. No
other module imports `tinker` or `baseten.loops` directly.

```python
class TrainingBackend(Protocol):
    base_model: str

    def start(self, *, lora_rank: int, resume_from: str | None) -> None: ...
    def tokenizer(self) -> PreTrainedTokenizerBase: ...

    # Sampling
    def sampler(self) -> "Sampler": ...            # sampler bound to the current weights
    def refresh_sampler(self, name: str) -> None:  # save_weights_and_get_sampling_client
        ...

    # Training
    def train_step(self, batch: list[TrainDatum], *, loss: Literal["importance_sampling", "ppo"],
                   learning_rate: float) -> StepMetrics: ...

    # Checkpoints
    def save(self, name: str) -> str: ...          # save_state; returns checkpoint id/path
    def list_checkpoints(self) -> list[str]: ...
    def close(self) -> None: ...                   # must deactivate billed runs (see 10.4)


class Sampler(Protocol):
    def sample(self, prompt_tokens: list[int], params: SamplingSpec, n: int) -> list[SampledSeq]: ...
    def compute_logprobs(self, tokens: list[int]) -> list[float | None]: ...
```

`SampledSeq` carries `tokens: list[int]`, `logprobs: list[float]` (one per sampled token) and
`stop_reason`. `TrainDatum` carries the full token sequence, a mask of which positions are
trainable completion tokens, the sampling logprob for each trainable position and the advantage.

### 2.2 Implementations

- `backends/tinker.py`: Tinker via the `tinker` SDK, auth from `TINKER_API_KEY`. Built first, for
  the primary target.
- `backends/loops.py`: Baseten Loops via `baseten.loops`, auth from `BASETEN_API_KEY`. Needed only
  for the fallback, the smoke model or a hosted baseline.

Each backend also names a **model family** (`qwen3` or `inkling`) that selects the chat-template
renderer and tool-call parser the shim uses (section 3).

Both are thin. Each must:

1. Create the training client with `create_lora_training_client(base_model=..., rank=cfg.lora.r)`.
2. After every optimizer step that should affect rollouts, call
   `save_weights_and_get_sampling_client(name=...)` and swap the sampler. A sampler is never reused
   across a weight update without being refreshed; record the sampler name in every captured turn.
3. Map `train_step` to `forward_backward(data, loss_fn=...)` followed by `optim_step(...)`.
4. Surface the service's `stop_reason` and token-level logprobs unchanged.

### 2.3 Config

Add `configs/hosted_tinker_inkling2_mini.yaml` for the primary target, and
`configs/hosted_loops_qwen36_27b.yaml`, `configs/hosted_loops_qwen36_35b_a3b_smoke.yaml` and
`configs/hosted_loops_qwen38.yaml` when those paths are used, each with a new
`backend:` block (`kind: loops|tinker`, `base_model`, `lora_rank`, `max_seq_len`,
`spend_cap_usd`, `deployment: dedicated|serverless`, `model_family: qwen3|inkling`). Keep the existing `harness`, `reward`,
`dataset` and `coevolution` blocks. Drop the `model.vllm_*` keys and `coevolution.drive_root`.

---

## 3. Pi shim (replaces the capture proxy's vLLM upstream)

### 3.1 Why

Pi 1.5.2 speaks OpenAI Chat Completions (`api: "openai-completions"`). Neither the Tinker nor the
Loops docs read above describe an OpenAI-compatible HTTP endpoint for a training run's sampler, so
the repo needs a local shim that accepts Pi's requests and turns them into token-level `sample`
calls.

### 3.2 Behavior

Evolve `src/pi_coevolve/capture_proxy.py` into `src/pi_coevolve/shim.py` (keep the guard screening
and session bookkeeping; replace `_extract_vllm_tokens_and_logprobs` and the upstream HTTP call).

For each `POST /v1/chat/completions`:

1. Read the session id from the bearer token (unchanged from today).
2. Render the messages and tool schema to tokens with the model family's renderer. For Inkling,
   that is tml-renderers' `Inkling2` renderer, fed Pi's OpenAI-shaped messages and tools through
   `chat.OpenAIMessage.from_openai_chat_dicts`, with the configured `reasoning_effort` (default
   low). For Qwen, it is the tokenizer's chat template with `enable_thinking=False` and
   `add_generation_prompt=True`. The rendered prompt tokens are the ground truth; never
   re-tokenize text later.
3. Call `Sampler.sample(prompt_tokens, params, n=1)` with the parameters from section 4.
4. Parse the completion tokens into an OpenAI assistant message with `tool_calls`, using the
   parser for the configured model family. For Inkling, that is the parser `Inkling2` returns with
   the rendered prompt; a parse error is recorded on the turn, never patched by hand. Qwen uses the
   `qwen3_xml` format in the current recipe.
5. Screen each tool call with the guard (section 8). Blocked calls are replaced with a text refusal,
   as today.
6. Record a `CapturedTurn` with `prompt_token_ids`, `completion_token_ids`, `per_token_logps`,
   `sampler_name`, `sampling_params`, `tool_calls`, `blocked_tool_calls`, `finish_reason`.
7. Return an OpenAI-shaped response. Support `stream: true` by emitting the finished completion as
   SSE chunks after sampling completes (true token streaming is not required).

### 3.3 Multi-turn consistency

Each turn's prompt is re-rendered from the full message history. The shim must check that the
previous turn's `prompt_token_ids + completion_token_ids` is a prefix of the new prompt tokens. If
it is not (the chat template re-rendered earlier content differently), log it and mark the turn
`prefix_mismatch=True`. Section 6 trains each turn independently with its own prompt, so a mismatch
is not fatal, but the rate must be reported (section 10.2).

### 3.4 Concurrency

The shim serves up to `grpo.max_concurrent_rollouts` sessions. Calls to the backend are async and
bounded by a semaphore. The shim must not share one sampler object across a weight refresh: it
reads the current sampler at the start of each request.

---

## 4. Sampling and logprob contract

This section resolves Copilot finding 2 (temperature) and finding 3 (truncation).

### 4.1 The problem today

The local recipe samples at `temperature: 0.8` and has vLLM return `processed_logprobs`, which are
logprobs after temperature scaling. `scripts/train_colab_qlora_grpo.py` then computes new logprobs
with a plain `log_softmax` of the raw logits. Those two distributions differ even when the weights
have not changed, so the PPO ratio is not 1 at step zero and clipping acts on noise.

### 4.2 Rule

1. **Sample at `temperature = 1.0`, `top_p = 1.0`, no `top_k`.** Under these settings the sampling
   distribution is the model's raw distribution, which is what the hosted `importance_sampling`
   and `ppo` losses compare against. The Tinker and Loops docs read on 2026-11-22 do not say whether
   returned sampling logprobs are computed before or after temperature, so any other temperature is
   allowed only after the check in 4.3 shows the numbers match.
2. **One context limit for sampling and training.** `backend.max_seq_len` is the only limit. The
   shim refuses to sample when `len(prompt) + max_tokens > max_seq_len` and ends the rollout with
   `finish_reason="length"` instead.
3. **No truncation in training.** A turn that does not fit `max_seq_len` is dropped from training
   and counted. It is never left-truncated (today's `load_training_turns` does this, which changes
   the conditioning context the old logprobs were computed under).
4. **Thinking stays minimal.** Qwen runs with `enable_thinking=False`, as in the current recipe.
   Inkling runs at `reasoning_effort: low`, rendered as a system-authored thinking-effort message.
   Raise it only as a deliberate experiment, since it changes rollout length and cost.

### 4.3 Logprob agreement check (required before any training step)

For a fresh run, before the first `train_step`:

1. Sample 16 completions from the current sampler.
2. For each, call `compute_logprobs(prompt + completion)` on the same sampler.
3. Compare the completion positions against the logprobs returned by `sample`.
4. Pass if the mean absolute difference is below 0.02 nats and no position differs by more than
   0.5 nats. Fail the run otherwise, and print both arrays for the worst sample.

Repeat the check whenever `temperature` or `top_p` changes in config.

---

## 5. Rollout sandbox

This section resolves Copilot findings 4 (isolation) and 5 (timeout cleanup).

### 5.1 The problem today

`src/pi_coevolve/colab_sandbox.py` runs Pi as the host user with `**os.environ`. Changing `HOME`
and `cwd` does not stop Pi or its tools from reading `tasks/*/tests`, `tasks/*/solution`, other
runs' checkpoints, or environment variables. On the hosted path the environment will hold
`BASETEN_API_KEY` or `TINKER_API_KEY`, which is worse than today's `HF_TOKEN` exposure. The text
guard cannot close this gap because a tool can run arbitrary code from an edited file.

On timeout, `subprocess.run(..., timeout=...)` kills Pi but not the processes its tools started,
which can keep editing the workspace while the verifier runs.

### 5.2 Rule

1. **Every rollout runs in a fresh container** built from the task's `environment/Dockerfile`
   (already present for all four tasks), with Pi installed from `docker/Dockerfile.pi-base`.
   - Only `/app` (a copy of `environment/app`) is mounted, read-write.
   - `tests/` and `solution/` are never mounted into the agent container.
   - Network: only the shim's address is reachable (a user-defined Docker network with no other
     egress). Pi's `models.json` points at the shim by container DNS name.
   - Environment: an explicit allowlist (`HOME`, `PATH`, `PYTHONPATH`, `APP_DIR`, `LANG`). No
     inherited host variables. No API keys of any kind.
   - Resource limits from each task's `task.toml`.
2. **Timeout kills the whole container** (`docker kill`, then wait for exit) before grading. No
   agent process survives into verification.
3. **Grading runs in a second, separate container** that mounts the agent's final `/app` read-only
   and the task's `tests/` read-only, and writes `reward.txt` to a mounted log directory.
4. The Docker-free `colab_local` mode stays available only for unit tests and is refused by the
   driver when `backend.kind` is `loops` or `tinker`.

### 5.3 Driver host

The driver (shim + orchestration + Docker) runs on any CPU machine with Docker: a laptop, a small
VM or CI runner. It holds the API key; the agent containers never see it.

---

## 6. Training loop

This section resolves Copilot finding 8 (silent empty batches) and carries forward the parts of
`train_colab_qlora_grpo.py` that stay.

### 6.1 Per round

1. Qualify or reuse the curriculum (section 7).
2. For each task in the curriculum, run `grpo.num_generations` rollouts through the shim and the
   sandbox.
3. Compute shaped rewards with the existing `reward.compute_harbor_reward` and group advantages with
   `coevolve.compute_group_advantages` (both unchanged).
4. Build `TrainDatum` items: one per turn of each rollout whose advantage is non-zero. Each datum
   carries the full sequence `prompt_token_ids + completion_token_ids`, a mask selecting the
   completion positions, the recorded `per_token_logps` for those positions and the advantage.
5. Call `backend.train_step(batch, loss="importance_sampling" or "ppo", learning_rate=...)`.
   - Default `ppo`. Tinker fixes the PPO clip at 0.2, which matches the current `clip_eps`.
   - KL is not part of the loss on Tinker; if a KL penalty is wanted, add it to the reward. Keep
     `kl_beta: 0.0` as today.
6. Call `backend.refresh_sampler(name=f"round_{n:02d}")`, then `backend.save(...)`.
7. Write round metrics and state (section 7).

### 6.2 Batch validity

Every datum must satisfy, or it is dropped and counted by reason:

- `len(completion_token_ids) == len(per_token_logps)` and both are non-empty.
- `len(full sequence) <= backend.max_seq_len` (section 4.2).
- `sampler_name` equals the sampler that was current when the round's rollouts started.

### 6.3 Empty batch rule

- If no group in the round has a non-zero advantage, log `no_signal` and skip the step. This is the
  only allowed skip.
- If at least one group has a non-zero advantage but zero datums survive 6.2, **fail the round**
  with the drop counts by reason. Do not advance state. Today this case is reported as a normal
  no-signal round, which hides a broken capture path.

### 6.4 Defaults

Carry over from `configs/colab_single_gpu.yaml` unless noted: LoRA `r=32`, `learning_rate=2e-5`,
`num_generations=4`, `epochs_per_round=1`. Change `temperature` to 1.0 (section 4.2). Raise
`max_seq_len` to the backend's enabled limit only after the smoke run in section 10 passes.

---

## 7. Curriculum state and resume

This section resolves Copilot finding 6.

### 7.1 The problem today

On restart, the loop rebuilds the curriculum from every non-mastered task instead of the previous
round's selected frontier, so a disconnect changes the training schedule.

### 7.2 Rule

1. Add `next_curriculum: list[str]` and `last_checkpoint: str` and `sampler_name: str` to
   `CoevolutionState`.
2. Save state atomically (write to a temp file, then `os.replace`) at the end of every round,
   after the checkpoint is saved.
3. On resume, load `next_curriculum` as-is, dropping only tasks no longer present in `tasks/`, and
   restore weights from `last_checkpoint` via the backend.
4. A round that failed (6.3) does not update state, so a resume repeats it.

---

## 8. Packaging

This section resolves Copilot finding 3 (guard missing from installed wheels).

### 8.1 The problem today

`pyproject.toml` only packages `src/`, so `safeagents/pi_rl_guard.py` is missing from an installed
wheel, and `capture_proxy.py` reaches it with a `parents[2]` path hack that breaks outside the
checkout.

### 8.2 Rule

1. Move the guard to `src/pi_coevolve/guard.py` and import it relatively from the shim.
2. Keep `safeagents/pi_rl_guard.py` as a thin wrapper that re-exports from `pi_coevolve.guard`, so
   the `local_safeagents_plugin` config path still works.
3. Remove the `sys.path` manipulation from the shim.
4. Add the hosted SDKs as optional extras: `loops = ["baseten-loops"]`, `tinker = ["tinker"]`.
   Pin exact versions when implementing.

---

## 9. Task fix: log-window blank lines

This section resolves Copilot finding 9.

`tasks/repo_cli.log-window/instruction.md` says blank lines must be counted in `malformed_lines`.
The oracle (`solution/solve.sh`) ignores blank lines, and `tests/test_outputs.py` expects a count of
3 for input with two blank and three invalid lines. An agent that follows the instruction scores 0.

Fix: change item 2 of the instruction to say blank lines are skipped and **not** counted, and only
malformed JSON lines or objects missing valid `ts`, `service` or `status` increment
`malformed_lines`. Re-run `scripts/validate_envs.py` for that task afterwards.

---

## 10. Acceptance tests and spend controls

### 10.1 Unit tests (no network)

Extend `tests/` with:

- A fake backend implementing section 2 with deterministic logprobs.
- Shim: renders, samples, parses tool calls, applies the guard, records turns, streams SSE.
- Batch validity and the empty-batch rule (6.2, 6.3), including the failing case.
- Resume restores `next_curriculum` exactly (7.2).
- Guard importable from an installed wheel (`pip install .` in a temp venv, then import).
- Sandbox: a rollout that spawns a background process and times out leaves no process running
  and no write to `/app` after the kill (Docker required; mark the test so CI can skip it).
- Sandbox: an agent command that runs `env` and `ls /tests` sees no API key and no tests.

### 10.2 Smoke run (hosted, small model)

On Inkling 2 Mini (Tinker), the primary target, after the gates in 1.2.3. Repeat on
`Qwen/Qwen3.6-27B` (Loops) only before relying on it as the fallback:

1. The logprob agreement check in 4.3 passes.
2. One round over all four tasks completes end to end: rollouts, grading, one `train_step`, sampler
   refresh, checkpoint, state save.
3. Report: rollouts run, rewards per task, datums trained, datums dropped by reason, prefix-mismatch
   rate (3.3), wall time, and spend.
4. Kill the driver mid-round and resume; the next round's curriculum equals the saved one.

### 10.3 Full run gate

Start full Inkling 2 Mini runs only after 10.1 and 10.2 pass, with `backend.spend_cap_usd` set.
The first full round repeats the 4.3 check. Compare each run's per-task rewards with the
Qwen3.8-27B baseline on the same tasks and reward config.

### 10.4 Spend controls

- `backend.spend_cap_usd` is required for hosted configs. The driver estimates spend from tokens
  sampled and trained (and, for dedicated Loops runs, elapsed run time), and stops cleanly before
  exceeding the cap.
- `backend.close()` runs in a `finally` block and on SIGINT/SIGTERM, and must deactivate a
  dedicated Loops run, since closing the Python client alone does not.
- The driver prints the run or deployment id at start so it can be stopped by hand if the driver
  dies.

---

## 11. Copilot finding map

The nine open findings from the Copilot review of PR #1, where each is fixed, and whether it
still matters on the hosted path.

| # | Finding | Hosted path | Fixed in |
|---|---|---|---|
| 1 | Drive sync copies the work directory onto itself | Moot (Drive sync removed) | 1.5 |
| 2 | PPO log probabilities ignore rollout temperature | Blocker until temperature is 1.0 or 4.3 proves agreement | 4.2, 4.3 |
| 3 | Guard module missing from installed wheels | Blocker | 8 |
| 4 | Agent process lacks filesystem and environment isolation | Blocker, worse (hosted API key in env) | 5.2 |
| 5 | Timeout leaves tool subprocesses running during verification | Blocker | 5.2 |
| 6 | Resume rebuilds curriculum instead of restoring saved frontier | Blocker | 7 |
| 7 | Truncated prompts invalidate captured completion probabilities | Moot once sampling and training share one limit and truncation is removed | 4.2 |
| 8 | Empty trainable samples silently skip active learning groups | Blocker, more important with new capture code | 6.3 |
| 9 | Contract incorrectly counts blank lines as malformed | Blocker (reward noise on one task) | 9 |

## 12. Suggested build order

1. Section 9 (one-line task fix) and section 8 (packaging). Done in PR #5.
2. Sections 6 and 7 with their unit tests in 10.1, against fakes. Done in PR #5.
3. Section 2 with the Tinker backend, then section 3 with the Inkling renderer, both against
   fakes. Done on branch `claude/inkling-tinker-port`; the real SDKs are not yet exercised.
4. Section 5 (Docker sandbox). The `docker` rollout mode is in PR #5; the separate grading
   container and network allowlist are not built yet.
5. The gates in 1.2.3 and the 4.3 check with a real key, then the smoke run in 10.2.
6. The full run gate in 10.3.
7. The Loops backend, only if the fallback, the smoke model or a hosted baseline is needed.
