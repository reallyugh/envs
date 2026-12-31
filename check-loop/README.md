# Check loop: "done" counts only when a check on the live system passes

A small extension for the [Pi](https://www.npmjs.com/package/@earendil-works/pi-coding-agent) coding agent, for infra and SecOps work.
Kubernetes is the example; any system you can check with a script will do.

**Not measured with a real model yet.** The tests use a scripted stand-in for the model. They prove that the parts work together, not that
models do better with it.

## The problem

An agent says "the fix is complete", and the service is as broken as before. The [finish check](../finish-check/README.md) next door reminds
the model once to look. But the model still decides whether it looked well enough, and its last message is all you get.

Here the model does not decide. Each time it says it is done, the extension runs **your** check against the live system:

- **Passed:** the run ends, and the evidence is printed under the model's report.
- **Failed:** the model gets the evidence and may go on, but never past the turn and time limits. There are at most 4
  checks, so the model is sent back at most 3 times.
- **Still failing at the end:** the run ends as `NOT FIXED`, whatever the model's last message claims.

## One example, three rounds

The task is the one in [`finish-check/try`](../finish-check/try/instruction.md): uploads over 10 MB are refused, and the limit comes from a
ConfigMap. This is the end of a test run on a real cluster, with the model's part scripted:

| Round | The model did | The check asked the service and got |
|---|---|---|
| 1 | changed the YAML file, said done | failed: it says `max upload 10M` |
| 2 | ran `kubectl apply`, said done | failed: still `max upload 10M`, because the pods read the value when they start |
| 3 | restarted the Deployment, said done | passed: `max upload 50M`, 20 times out of 20 |

```
--- check-loop: PASSED: the check passed in round 3
round 1: failed, exit code 1, 0.9 s
  FAIL: the service uploads says "max upload 10M", and it has to say "max upload 50M"
...
evidence: /path/to/evidence.json
```

## How a run can end

| Outcome | Exit code | When |
|---|---|---|
| `PASSED` | 0 | the check passed after the model's last change |
| `NOT FIXED` | 3 | the last check failed, and the rounds, turns or time are used up |
| `NOT CHECKED` | 4 | the cluster could not be reached, the run ended before a check (an error, a limit, a cut-off reply), or a second message came after it |
| `CHECK BROKEN` | 5 | the check crashed, took too long, gave no clear answer, or was changed during the run |

The last two are never a pass, and they are not the model's fault. The model is not asked to go on after them.

## Use it

Pi 1.5.2 needs Node.js 22.19 or newer. Put your check in a folder of its own, outside the folder the model works in:

```bash
CHECK_LOOP=/path/to/check-folder pi -e check-loop/check_loop.ts --print "Uploads over 10 MB are refused. ..."
```

| Setting | Normal value | Meaning |
|---|---|---|
| `CHECK_LOOP` | none | the folder with `check.sh`, and `state.sh` if you have one |
| `CHECK_LOOP_OUT` | a new folder in `~/.check-loop` | where the evidence goes |
| `CHECK_LOOP_ROUNDS` | 4 | checks per run; the model is sent back one time fewer |
| `CHECK_LOOP_TURNS` | 30 | model turns per run |
| `CHECK_LOOP_SECONDS` | 720 | seconds per run, checks included |
| `CHECK_LOOP_CHECK_SECONDS` | 60 | seconds per check |

It is for one-shot runs (`pi --print` or `--mode json`) and turns itself off in an interactive session. Don't load the finish check with it.
**Give Pi one message per run.** A second message could undo what was checked, so it withdraws the outcome: the run ends as `NOT CHECKED`.

### Try it on kind

You need Docker, [kind](https://kind.sigs.k8s.io), kubectl and Pi with a model set up.

> **Warning:** the model runs shell commands on your machine, as you. Use a throwaway VM or container.

```bash
bash check-loop/example/try.sh --provider NAME --model ID
kind delete cluster --name check-loop
```

## Write a good check

`check.sh` is run with `bash`, inside its folder, and answers in one of three ways:

| It prints a line starting with | Exit code | Meaning |
|---|---|---|
| `PASS` | 0 | the reported problem is gone |
| `FAIL` | 1 | the problem is still there |
| anything | 2 | could not reach what it checks |

Both the word and the exit code are needed. So a script that stops halfway, or a `kubectl` that cannot connect, does not count as an answer.
[`example/check.sh`](example/check.sh) is a complete one.

- **Start from the report, not from the fix.** "Uploads over 10 MB are refused" becomes "ask the service what it accepts".
- **Test what users see, through the service.** A check that reads the YAML or the ConfigMap would have passed round 2 above, with every user still refused.
- **Ask more than once.** With two pods, one request can reach the good one by luck.
- **Wait for a rollout to finish,** or a good fix fails because old pods still answer.
- **Say what you saw, not what to do.** The output goes to the model. "The service says 10M" is evidence; "restart the pods" is the answer.
- **Never print secrets.** The output goes to the model and to a file.
- **Don't write into the check's own folder.** Any change there, even a log file, ends the run as `CHECK BROKEN` at the next check. Use `mktemp`.
- **It must not change anything in the system.** Give it its own account. [The example's](example/checker-rbac.yaml) can read, and send GET requests to one service.
- **Keep the `FAIL` line the same for the same failure.** Times, addresses, pod name endings and "3 of 20" are ignored; other changing text is not.
- **Several parts?** Print a line starting with `OK` for each part that passes. The model is told that those must stay so.

**How a bad check fools you.** The loop is only as good as the check, and the model works until the check passes, not until the job is done.
The example check has such a gap: someone could write `50M` straight into the Deployment, which the task forbids, and it would pass. It cannot test
"still works after a restart" either, because that would mean restarting. Read the changes yourself. Before you rely on a check, run it on
the broken system and see it fail.

`state.sh` is optional. It prints what a repair could change, without status or times. Only a hash of it is kept.

## The evidence file

`evidence.json` is written after every round. Each round has:

- `command`, `exit_code`, `started_at`, `seconds`, `result`, and `output` (at most about 2,000 characters; the whole output, up to about 1 MB, is in `round-N.txt`);
- `fingerprint`: the same for the same failure;
- `stuck`: `true` when the failure is the same as last time **and** nothing in `state.sh` changed. It is `null` when the state is not known. The loop only notes this; it does not stop for it;
- `used`: turns, tokens and seconds so far. Tokens are `null` if the model server reports none; `replies_without_token_count` says how many are missing from the sum;
- `history`: how often Pi shortened the conversation, and how often the prompt no longer fitted. The second is Pi's own judgement of the
  server's answer. A server that cuts the prompt without saying so is not noticed.

## What protects the check, and what does not

The check and the evidence sit outside the model's folder. The model's shell is not told where. The check folder is hashed at the start and again before every
round; any change ends the run as `CHECK BROKEN`. The evidence is kept in memory and written again each round, and a change by someone else is noted.

**This stops accidents, not an attacker.** The model's commands run as the same user as Pi, so they could:

- find and read the check, use its kubeconfig, or change a file between the hash and the run;
- change what the check uses but the hash does not cover: `kubectl` itself, or files in your home folder;
- change the evidence after Pi has ended, or stop Pi;
- make the service say the right words without fixing anything.

For real separation, run Pi's tools in a container or as another user, so that the extension and the check stay outside. Pi's security guide describes this.

## Other limits

- One check that passes is one moment. It does not prove that the fix lasts, or that nothing else broke.
- A failing check costs more model turns and tokens.
- If the cluster is away for a moment, the run ends as `NOT CHECKED`; the check is not tried again. Put a short retry in your check if you need one.
- It uses Pi's `agent_before_settle` event. Tested with Pi 1.5.2, on Linux.

## Tests

No model is needed.

```bash
node --experimental-strip-types --test check-loop/tests/check_loop.test.mjs   # Node 22.6 or newer; the second half needs Pi 1.5.2
bash check-loop/tests/e2e.sh                                                 # Docker, kind, kubectl, Pi 1.5.2
```

The second one runs the real Pi on a real cluster three times: the three rounds above, a model that never fixes it, and one that is right the
first time (one check, no extra model turn). The model's replies are fixed in advance.
