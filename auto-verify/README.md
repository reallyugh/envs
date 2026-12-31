# Auto-verify: run the project before and after, and let a program compare

A wrapper around the [Pi](https://www.npmjs.com/package/@earendil-works/pi-coding-agent) coding agent, for changes to code you already run:
dependency updates, fixes to scripts, small repairs. It needs Python 3.12 and stock Pi 1.5.2, and
[uv](https://docs.astral.sh/uv/) to check dependency updates.

## The problem

You ask an agent for one change. It makes it, the project's tests pass, and it reports that it is done. Something else now behaves differently,
nobody asked for that, and no test covers it. You find out in production.

## What it does

1. The model says "done". That is not taken as proof.
2. A second, fresh copy of the model gets the task, the change and a copy of the old and the new version. It writes up to ten small scripts that
   call the project and print the results. It never sees the first conversation.
3. A program runs every script in both versions and compares the outputs. No model decides whether they differ.
4. A difference counts as wanted only if the second model quotes the line of the task or of the project that asks for it, and the program finds that line.
5. What is left goes back to the first model, with the script and both outputs. After its repair the same scripts run again. It is sent back at most twice.

## A small example

The task is one of this repo's own, [`repo_semver.prerelease-order`](../envs/tasks/swe/repo_semver.prerelease-order/instruction.md): versions are sorted wrongly.
The change puts the order right and also "tidies up" a function that returns the highest version. The project's own tests pass. The first model is told:

```
[1] Gives other results than before: max_satisfying() on plain releases
before: ['1.2.9', 'v1.2.10'] -> v1.2.10
now:    ['1.2.9', 'v1.2.10'] -> 1.2.10
```

The new sort order also differs, but the task asks for it, so it is not sent back. After the repair, the first model's work also passes the task's
hidden tests, which it did not before. See it yourself, without a model or a key:

```bash
npm install -g @earendil-works/pi-coding-agent@1.5.2     # Node.js 22.19 or newer
pip install pytest
python3 auto-verify/example/demo.py
```

The replies in this example are scripted. It shows that the machinery works, not how well a model does.

## What we measured

The same untrained model, Qwen3.6-35B-A3B with thinking off, on 60 practice tasks, 7 tries per task with each version. Hidden tests decided.

| | Solved |
|---|---|
| Stock Pi | 200 of 420 (48%) |
| With auto-verify | 317 of 420 (75%) |

That is 28 points more (95% range: 22 to 34). 48 of the 60 tasks did better and 4 did worse. Of the tries the model had called done, the check
turned 111 from wrong to right and none from right to wrong.

**This folder is not the exact program behind those numbers.** The messages, the comparison and the limits are the same. The measured one ran inside our test
harness, with separate file permissions for each part, a filter on the model's commands and a time limit on each of them. This version runs stock Pi directly, and has only been
run with scripted replies so far.

**Later fixes, and what they mean for these numbers.** A review of this folder found faults, now fixed. Two of them were in the measured program as well:

- It ignored a failed `uv sync`. In such a try the scripts could show nothing, or show a difference that was not real.
- It could leave commands running that a model had started. Our grader stopped those that were still working in the project's folder before it tested the work.

"Solved" was decided by hidden tests, never by the verdict of auto-verify, and the same way for both rows. So a false "no difference" could not turn a failed
try into a solved one. These faults can have changed how much the check helped, and the counts under "What it missed". We have not counted how often they
happened. One more change since: `python3` in a script is now the one from the version's own `.venv`, if there is one.

**What it costs.** Per try, on average:

| | Stock Pi | With auto-verify |
|---|---|---|
| Seconds | 109 | 214 |
| Turns, first model | 25 | 30 |
| Turns, second model | 0 | 24 |
| Tokens read, both models | 309,270 | 678,135 |
| Tokens written, both models | 5,742 | 11,035 |

**What it missed.** At its first comparison it found something in 143 wrong tries and nothing in 45 others. It also raised 19 false alarms on tries that were
already right. None of those ended up wrong.

## Read this before you trust the numbers

- **One model, one kind of task: dependency updates.** Most of these must not change behaviour, which is where comparing old and new fits best. The
  result says nothing about building something new, or about Kubernetes.
- **60 tasks, not 420.** Seven tries of one task are repeats, not independent tasks.
- **Practice tasks.** We had tried the comparison on scripted fixes of these tasks and repaired two general faults. A repeat on tasks we did not use is
  still to be done.
- **No comparison with a plain instruction** such as "compare the old and the new behaviour before you finish".

## Known weak spots

- **A wrong excuse.** The second model can quote a real line that does not really ask for the difference. In the test this let through 13 of the 80 checked
  tries that still failed. Read the quoted lines in the evidence.
- **What no script touches is not seen.** "No unexplained difference" is not "correct".
- **It compares behaviour, not decisions.** A wrong version that behaves the same, or a wrong report, passes.
- A bug that was there before and still is shows no difference.

## Try it on your project

> **Warning:** both models run shell commands on your machine, as you, and the scripts they write are run too. Use a throwaway VM or container and a
> copy of the project. **Both models' own shells see your whole environment, API keys included,** also when the second model tries out its scripts. Only when this
program runs the scripts itself are your variables left out, and even then nothing stops them from reading your files.

```bash
python3 auto-verify/auto_verify.py --task task.md --project ./my-copy --out ./evidence -- --provider NAME --model ID
```

The task file is plain text, and the first model works in `--project`. For the tasks in this repo add `--task-folder /app`.

| Exit code | Meaning |
|---|---|
| 0 | No unexplained difference, or nothing to check because only Markdown changed |
| 1 | Differences are left. The first model may have explained them |
| 2 | **Not checked:** no script showed anything, part of the change could not be compared, or the check itself failed or was stopped |
| 3 | The first model did not finish |

`evidence/evidence.md` holds every script, its command, the old and the new output, and what became of it. `sent-back-1.txt` is what the first model was told.
Outputs can contain your data: look before you share them.

## Limits

- First model: 100 turns and 65,536 generated tokens, repairs included. Second model: 60 turns and 32,768 tokens. The limit is checked between turns.
- Ten scripts, 90 seconds per run. The whole run stops sending messages after 60 minutes (`--max-minutes`).
- A script that crashes or hangs in both versions, or prints something else each time, is reported as **not checked**, never as passed. One that worked before
  and crashes or hangs now is a finding.
- **Dependency updates** are compared only if both versions can be installed with `uv`, each in its own `.venv`: from `uv.lock`, or else from a `requirements.txt`
  in the project's main folder. If any other dependency file changed (`package.json`, `requirements-dev.txt`, a `pyproject.toml` without a lock, a Dockerfile),
  the result is **not checked** unless a difference was found. If installing fails after such a change, the check stops there: **not checked**. Without a dependency change, other projects run with what is on the machine.
- Files over 1 MB, links and file permissions are not copied. If one of them changed, the result is **not checked** as well.
- If the time runs out before every script has run, or a script no longer gives a usable result after the repair, the result is **not checked**.
- At the end, at the time limit and on Ctrl-C or SIGTERM, every command the models started is stopped. `kill -9` on this program cannot be caught. On macOS a
  command that a model put in the background can survive; we have only tested Linux.
- Version numbers of moved packages are ignored in the comparison. This reads `uv.lock` only.

## Tests

No model and no key. With the real Pi and uv, about two minutes:

```bash
python3 -m pytest -q auto-verify/tests
```
