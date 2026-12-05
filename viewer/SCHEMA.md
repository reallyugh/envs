# `tracecap.v1`: the viewer's own trajectory format

Use the traces branch's schema (`traces/schema.py`, `schema_version: 1`) when you can; the
viewer reads it directly. `tracecap.v1` is a lighter format for traces from other harnesses or
written by hand. It is close to the OpenAI chat format on purpose.

```json
{
  "schema": "tracecap.v1",
  "id": "k8s-crashloop-0003",
  "meta": {
    "task": "k8s.crashloop-bad-config",
    "category": "k8s",
    "source": "teacher",
    "model": "provider/model-name",
    "harness": "pi",
    "env": "kind",
    "example": false
  },
  "instruction": "optional; otherwise the first user message is the task",
  "messages": [
    {"role": "system", "content": "ignored by the viewer"},
    {"role": "user", "content": "The orders-api deployment ..."},
    {"role": "assistant", "content": "Checking pods.", "reasoning": "optional",
     "tool_calls": [{"id": "c1", "function": {"name": "bash",
                     "arguments": "{\"command\": \"kubectl get pods -n shop\"}"}}]},
    {"role": "tool", "tool_call_id": "c1", "content": "NAME ...", "exit_code": 0,
     "stderr": "optional", "blocked": ["optional guard rule ids"]}
  ],
  "verifier": {"passed": true, "reward": 1.0, "output": "check ... ok"}
}
```

* `meta.source` is `teacher` or `rollout`; `meta.category` is free text (`swe`, `k8s`,
  `sysadmin`, `docker` ...). Both drive sampling and the gallery's grouping.
* `arguments` may be a JSON string or an object. `edit`/`write`-style arguments
  (`path` + `oldText`/`newText`, `old_string`/`new_string`, `content`, `edits`, `patch`) become diffs.
* `verifier.passed` defaults to `reward >= 1.0` when only `reward` is given.

## Normalized form (what the renderers consume)

Every input becomes `Trace{id, meta, steps[]}` where each step has a `kind`:
`instruction`, `assistant`, `tool_call`, `tool_result`, `monitor`, `verifier`. It is written
next to each viewer page as `trace.json`.
