# RL recipe: SFT first, then GRPO

**Status: unproven.** We ran the GRPO step twice on a 4B model (Qwen3.5-4B) with the same code, settings and GPU
type. Measured against an SFT-only model on tasks neither had trained on, one run finished ahead and the repeat
finished behind (the repeat's gap was within the noise). The two results differ by more than one evaluation's error
bar allows for. Treat this as a recipe to test, not one that is known to work.

Two things to know when reading that:

- Both runs started GRPO from the **untrained** model, not from the SFT model. The SFT-then-GRPO order described
  here has not been run end to end by us.
- Both runs finished above the untrained model too. For the repeat that comparison spans different sessions, so it
  is weaker evidence.

Those runs used a training driver that is not part of this repository. See [What this repository has and
lacks](#what-this-repository-has-and-lacks) before expecting a one-command reproduction.

## The idea

1. **SFT (copy good examples).** A stronger "teacher" model attempts the tasks. Keep only the attempts the grading
   script passes, and train the small model (a LoRA adapter) to imitate those transcripts.
2. **GRPO (practise).** The model attempts each task several times. A script grades every attempt. Attempts that did
   better than the average for *that task* are made more likely, and those that did worse less likely.

SFT comes first because GRPO only learns from tasks the model sometimes passes. If every attempt at a task passes,
or every attempt fails, there is nothing to compare and the task teaches nothing.

## GRPO settings we used

| Setting | Value |
|---|---|
| Tasks to practise on | those the starting model passed 1, 2 or 3 times out of 4 |
| Attempts per task | 8 |
| Reward | pass = 1, fail = 0, no bonus |
| Advantage | (reward - task mean) / (task std + 1e-6) |
| Update | one LoRA update after every 8 tasks (8 x 8 = 64 attempts) |
| Pass | every practice task once; 3 passes planned, stopping early if 2 passes in a row do not improve the best practice pass rate by more than 0.02 |
| LoRA | rank 32, alpha 64, on attention, MLP and Gated DeltaNet mixer layers, bf16 (no 4-bit) |
| Optimizer | learning rate 2e-5, PPO clip 0.2, 1 epoch per update, no KL penalty |
| Sampling | temperature 0.8, top_p 1.0, thinking off |
| Limits | 32,768 tokens of context (same in training), 40 steps and 360 s per attempt |

If you start GRPO from an SFT model, pick the practice tasks by grading **that** model, not the untrained one.

## Measuring before and after

- Set aside tasks **before** any training and never use them for SFT data, GRPO practice or tuning. Splitting by
  groups of related tasks is safer than splitting single tasks.
- Grade the model before and after on those tasks, with several attempts per task and the same settings, ideally in
  the same session on the same hardware.
- Compare task by task and report an interval, not just two averages.
- Train more than once. An interval from one evaluation does not cover run-to-run training luck, which in our two
  runs was large. Two runs are still too few to estimate the average effect of the recipe.

## Lessons

- **Read the traces.** A rising pass rate can mean the model found a way to cheat the grader. Read passing attempts,
  not only failing ones.
- **Keep graders and reference solutions where the agent cannot read or change them.** Blocking suspicious commands
  by pattern helps but is not a security boundary. Agent-written code also runs while it is being graded, so isolate
  grading too.
- **Check what the trainer drops.** If `max_seq_len` is shorter than the serving context, long turns are discarded,
  often the final ones. We once lost a large share of turns this way.
- **Back up the adapter after every update** to storage that outlives the machine, and check you can resume from it.
- **Cap spending** in money or GPU units before starting, and release the machine when the run ends.

## What this repository has and lacks

The GRPO loop here is [`scripts/coevolve_loop.py`](../scripts/coevolve_loop.py), which calls
[`scripts/train_colab_qlora_grpo.py`](../scripts/train_colab_qlora_grpo.py). Neither has been used for a training
run from this repository, and they differ from the settings above.

| Need | Here | Gap |
|---|---|---|
| Teacher transcripts | [`traces/generate.py`](../traces/generate.py), then [`traces/filter.py`](../traces/filter.py) writes `sft.jsonl.gz` from verified passes (see [envs/README.md](../envs/README.md)) | **No SFT trainer.** Bring your own (for example TRL with PEFT) |
| Starting GRPO from SFT | `merge_adapter_into_base` in [`src/pi_coevolve/merge.py`](../src/pi_coevolve/merge.py), then set `model.name` to the merged folder | No option to pass a starting adapter. This route is untested: check that the merged weights really changed |
| A 4B config | [`configs/colab_single_gpu.yaml`](../configs/colab_single_gpu.yaml) as a template (it targets a 27B in 4-bit) | **No 4B config.** You must set the model, `load_in_4bit: false`, LoRA target modules, `max_seq_len: 32768` (the template has 16384) and `reward.w_tool_efficiency: 0` |
| GRPO update | group advantages and clipped loss, as above | One update per round over all active tasks, not one per 8 tasks. `rounds` is the nearest thing to passes |
| Choosing practice tasks | after each round, the next round keeps tasks with mixed results | No separate grading of the starting model, and no early stop |
| Attempt limits | `agent_timeout_sec` | The loop does not enforce `agent_step_limit` |
| Held-out split | [`evals/splits.json`](../evals/splits.json) has `dev` and `test` | **The loop ignores it.** It trains on everything in `dataset.local_tasks_dir`, and the default, `tasks/`, includes `test` tasks. Point it at a folder without them |
| Before and after | [`evals/run.py`](../evals/run.py) with `--split test --reps N` against your served model | It uses its own agent loop, not `pi`, so it is not the same setup as the training attempts. [`scripts/eval_heldout.py`](../scripts/eval_heldout.py) reports intervals, but the loop here does not write the files it reads |
| Grader isolation | `harness.sandbox: docker` keeps the agent in a container; [`safeagents/pi_rl_guard.py`](../safeagents/pi_rl_guard.py) screens tool calls | The Colab sandbox is **not isolated**. In both modes the verifier runs on the host. The reference solutions in this repository are public, so they do not make a secret test set |
| Reading traces | [`viewer/`](../viewer/README.md), and each round's `traces.jsonl` | |
| Backups | the loop copies its work folder to Google Drive after each round, if mounted | Nothing is saved mid-round and there is no upload elsewhere |
| Spend caps | `--max-usd` in `evals/` and `traces/`; `spend_cap_usd` for the hosted Tinker loop | **No cap on the Colab GRPO loop.** Watch it and release the runtime yourself |
