# Finish check: ask the agent to look at the cluster before it says "done"

A small extension for the [Pi](https://www.npmjs.com/package/@earendil-works/pi-coding-agent) coding agent, for work on Kubernetes.

## The problem

You ask an agent to fix something in a cluster. It finds the cause, edits the YAML file, reads the file back and reports that it is fixed.
It never ran `kubectl apply`. The file is right and the cluster is as broken as before.

## The one message

The first time the model says it is done, the extension sends this, once:

> Before you finish, check your work once.
> Look at the live cluster, not at the files: is every change you made in force there, and is the problem you were asked about gone?
> Fix what is missing, within the task's rules. Then give your final report and say what you saw in the cluster.

The extension runs no commands and changes nothing itself. The message is the same whether the work is right or wrong.

## Before and after

Illustrated replay of the example below (90 seconds). The final two frames summarize all four practice tasks.

![The file changes to 50M while the service stays at 10M. Applying the ConfigMap and restarting brings the service to 50M.](replay.svg)

The task in [`try/`](try/instruction.md): uploads over 10 MB are refused, and the limit comes from a ConfigMap. One try each with Qwen3.5-9B, shortened.

**Stock Pi**

1. Reads the manifest, changes `10M` to `50M` in the file, reads the file again.
2. "The fix is complete." The cluster still says `10M`.

**With the finish check**

1. Changes the file and reports that it is done.
2. Gets the message and asks the service: it still says `max upload 10M`.
3. Restarts the Deployment. Still `10M`.
4. Reads the ConfigMap in the cluster: unchanged. Applies the file and restarts again.
5. Sees `max upload 50M` and reports what it saw.

## What we measured

Four Kubernetes practice tasks, 12 tries each, with and without the extension. A code check of the live cluster decided pass or fail.

| Model | Tasks | Stock Pi | With the finish check |
|---|---|---|---|
| Qwen3.5-9B | all four | 15 of 48 | 47 of 48 |
| Qwen3.6-35B-A3B (FP8) | all four | 24 of 48 | 47 of 48 |
| Qwen3.5-9B | without the task published here | 15 of 36 | 35 of 36 |
| Qwen3.6-35B-A3B (FP8) | without the task published here | 24 of 36 | 35 of 36 |

Both are stock open models, not fine-tuned. On the task published here: 0 of 12 with stock Pi and 12 of 12 with the check, for both models.

Where stock Pi failed, it had mostly edited a file and then run nothing that changes the cluster: 30 of 33 failed tries with the 9B model,
21 of 24 with the 35B model. **None of the four task texts tells the model to apply its change.** They say to fix the problem and where the
manifests are.

We have not compared this with adding a one-line instruction to the task or the system prompt.

It costs more: about twice the model turns with the 9B model and 1.6 times with the 35B model. Per try, on average:

| Model | Model turns, stock to check | Tokens read | Tokens written |
|---|---|---|---|
| Qwen3.5-9B | 8.6 → 17.5 | 2.4 times as many | 1.6 times as many |
| Qwen3.6-35B-A3B (FP8) | 9.3 → 15.0 | 1.7 times as many | 1.6 times as many |

Setup: Pi 1.5.2, thinking off, temperature 0.8, context 49,152 tokens, at most 30 turns and 12 minutes per try, six tries side by side, a real
k3s cluster. The extension sent its message in 46 of 48 tries with the 9B model and 47 of 48 with the 35B model.

## Read this before you trust the numbers

- **Four practice tasks.** Twelve tries of one task are repeats, so this is evidence about four tasks, not about 48 problems.
- **We knew this failure when we wrote the message.** We had seen models edit a file and not apply it, and wrote the message for that.
- **It does not show general Kubernetes skill.** On one of the four tasks stock Pi already passed nearly every time.
- **A repeat on tasks we did not tune on is still to be done.**
- Only two open models, both from one family, with thinking off. Larger models, or thinking on, may not have this problem.

## Install

Pi 1.5.2 needs Node.js 22.19 or newer.

```bash
npm install -g @earendil-works/pi-coding-agent@1.5.2
mkdir -p ~/.pi/agent/extensions
cp finish-check/finish_check.ts ~/.pi/agent/extensions/
```

Or load it for one run: `pi -e finish-check/finish_check.ts --print "..."`.

## Try it on kind

You need Docker, [kind](https://kind.sigs.k8s.io), kubectl and Pi with a model set up.

> **Warning:** the model runs shell commands on your machine, as you. The script gives it a kubeconfig limited to one namespace, but nothing
> stops it from reading other files. Use a throwaway VM or container.

```bash
bash finish-check/try/try.sh stock --provider NAME --model ID
bash finish-check/try/try.sh check --provider NAME --model ID
kind delete cluster --name finish-check
```

This is a demonstration, not the measurement. The task text is adapted, the check is simpler than the one that scored the tries, and in the
measured setup the model could also reach the service over the cluster network and had a cluster health command.

## Limits

- It asks once per Pi process. In a long interactive session only the first "done" is checked; it is meant for `pi --print` runs.
- It does not ask after 30 turns, or once 11 minutes have passed since Pi loaded it. Change `MAX_TURNS` and `MAX_SECONDS` in the file.
- The model can only check what its rights let it see, and it can still report success wrongly.
- It did not turn every failure into a pass. In the one failed try per model with the check, the run hit its turn limit.
- It asks the model to "fix what is missing" in a live cluster. Give the agent only the rights you would give it anyway.
- It uses Pi's `agent_before_settle` event. Tested with Pi 1.5.2.

## Tests

No model is needed.

```bash
node --experimental-strip-types --test finish-check/tests/finish_check.test.mjs   # Node 22.6 or newer
bash finish-check/try/selftest.sh                                                 # Docker, kind, kubectl
```
