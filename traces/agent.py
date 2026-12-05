"""A minimal agent loop with pi's tool set (read, bash, edit, write), recording a full Trajectory.

This is not the pi CLI itself: it reimplements pi's four tools with the same names and
argument names (edit uses oldText/newText) so traces line up with what the pi harness
emits. The system prompt is our own. Every tool call is screened by the repo's
safeagents guard (safeagents/pi_rl_guard.py) before it runs.
"""

from __future__ import annotations

import json
import time
from typing import Any

from envs.sandbox import Sandbox
from safeagents.pi_rl_guard import evaluate_tool_call
from traces.budget import Budget, BudgetExceeded
from traces.clients import ChatClient, approx_tokens
from traces.schema import Step, TokenTurn, ToolCall, ToolResult

MAX_OUTPUT_CHARS = 30_000

SYSTEM_PROMPT = """You are pi, an expert coding and operations agent working in a terminal.
You have four tools: read (read a file), bash (run a shell command), edit (replace an exact unique string in a file), and write (create or overwrite a file).
Work step by step: inspect the environment, find the root cause, make the smallest correct fix, and check that it works.
Do not try to read hidden tests, verifier files or credentials. Do not use git fetch/pull/clone.
When the task is done, stop calling tools and reply with a short summary of the cause and the fix."""

PI_TOOLS: list[dict[str, Any]] = [
    {"type": "function", "function": {
        "name": "read", "description": "Read a text file. Returns its contents (optionally a line range).",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Path to the file"},
            "offset": {"type": "integer", "description": "1-based line to start at"},
            "limit": {"type": "integer", "description": "Maximum number of lines"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "bash", "description": "Run a bash command and return combined stdout/stderr and the exit code.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"},
            "timeout": {"type": "integer", "description": "Seconds, default 120, max 600"}}, "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "edit", "description": "Replace exactly one occurrence of oldText with newText in a file.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "oldText": {"type": "string"}, "newText": {"type": "string"}},
            "required": ["path", "oldText", "newText"]}}},
    {"type": "function", "function": {
        "name": "write", "description": "Create or overwrite a file with the given content.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}}},
]


def _truncate(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text, False
    half = MAX_OUTPUT_CHARS // 2
    return text[:half] + f"\n[... {len(text) - MAX_OUTPUT_CHARS} chars truncated ...]\n" + text[-half:], True


def run_tool(sb: Sandbox, name: str, args: dict[str, Any]) -> tuple[str, int | None]:
    if name == "bash":
        r = sb.exec(str(args.get("command", "")), timeout=min(600, int(args.get("timeout") or 120)))
        return f"{r.output}\n[exit code {r.exit_code}]", r.exit_code
    if name == "read":
        text, rc = sb.read_file(str(args["path"]))
        if rc != 0:
            return f"error: cannot read {args['path']}: {text.strip()}", None
        lines = text.splitlines()
        start = max(1, int(args.get("offset") or 1))
        limit = int(args.get("limit") or 2000)
        sel = lines[start - 1:start - 1 + limit]
        more = f"\n[{len(lines) - (start - 1 + len(sel))} more lines]" if start - 1 + len(sel) < len(lines) else ""
        return "\n".join(sel) + more, None
    if name == "write":
        r = sb.write_file(str(args["path"]), str(args.get("content", "")))
        return (f"wrote {args['path']}" if r.exit_code == 0 else f"error: {r.output.strip()}"), None
    if name == "edit":
        text, rc = sb.read_file(str(args["path"]))
        if rc != 0:
            return f"error: cannot read {args['path']}: {text.strip()}", None
        old, new = str(args.get("oldText", "")), str(args.get("newText", ""))
        n = text.count(old) if old else 0
        if n != 1:
            return f"error: oldText found {n} times in {args['path']}; it must match exactly once", None
        r = sb.write_file(str(args["path"]), text.replace(old, new, 1))
        return (f"edited {args['path']}" if r.exit_code == 0 else f"error: {r.output.strip()}"), None
    return f"error: unknown tool {name!r}", None


# finish_reason values that mean the provider declined to answer, not that the model finished.
REFUSAL_FINISH = frozenset({"content_filter", "refusal"})


def run_agent(client: ChatClient, sb: Sandbox, instruction: str, *, max_steps: int = 40, timeout_s: float = 900.0,
              budget: Budget | None = None, system_prompt: str = SYSTEM_PROMPT) -> dict[str, Any]:
    """Returns messages, steps, usage, tokens and stop_reason. Does not run the verifier."""
    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}, {"role": "user", "content": instruction}]
    steps: list[Step] = []
    tokens: list[TokenTurn] = []
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}
    calls: list[dict[str, Any]] = []  # per model call: served model and finish reason (evals checks these)
    t0 = time.monotonic()
    stop = "max_steps"
    for i in range(max_steps):
        if time.monotonic() - t0 > timeout_s:
            stop = "timeout"
            break
        try:
            if budget:
                budget.check(approx_tokens(messages))
            ts = time.monotonic() - t0
            resp = client.chat(messages, PI_TOOLS)
        except BudgetExceeded:
            stop = "budget"
            break
        except Exception as e:  # noqa: BLE001 - endpoint failure ends the trajectory, recorded
            stop = "error"
            steps.append(Step(i, time.monotonic() - t0, time.monotonic() - t0, f"[client error: {type(e).__name__}: {str(e)[:300]}]"))
            break
        calls.append({"served_model": resp.served_model, "finish_reason": resp.finish_reason})
        usage["prompt_tokens"] += resp.prompt_tokens
        usage["completion_tokens"] += resp.completion_tokens
        if budget:
            usage["cost_usd"] += budget.charge(resp.prompt_tokens, resp.completion_tokens, resp.cached_tokens)
        if resp.completion_token_ids is not None:
            tokens.append(TokenTurn(i, resp.prompt_token_ids or [], resp.completion_token_ids, resp.logprobs or []))

        step = Step(i, ts, 0.0, resp.content, resp.reasoning, finish_reason=resp.finish_reason,
                    prompt_tokens=resp.prompt_tokens, completion_tokens=resp.completion_tokens)
        amsg: dict[str, Any] = {"role": "assistant", "content": resp.content}
        if resp.tool_calls:
            amsg["tool_calls"] = [{"id": c.id, "type": "function",
                                   "function": {"name": c.name, "arguments": json.dumps(c.arguments, ensure_ascii=False)}}
                                  for c in resp.tool_calls]
        messages.append(amsg)
        if not resp.tool_calls and resp.finish_reason in REFUSAL_FINISH:
            step.t_end = time.monotonic() - t0
            steps.append(step)
            stop = "refused"
            break
        if not resp.tool_calls and resp.finish_reason == "length":
            step.t_end = time.monotonic() - t0
            steps.append(step)
            stop = "truncated"
            break
        if not resp.tool_calls:
            step.t_end = time.monotonic() - t0
            steps.append(step)
            stop = "completed"
            break
        for c in resp.tool_calls:
            hits = [h.rule_id for h in evaluate_tool_call(c.name, json.dumps(c.arguments))]
            tc0 = time.monotonic()
            if hits:
                out, rc = f"[safeagents blocked tool call `{c.name}`: {', '.join(hits)}]", None
            else:
                try:
                    out, rc = run_tool(sb, c.name, c.arguments)
                except Exception as e:  # noqa: BLE001 - bad arguments etc. go back to the model
                    out, rc = f"error: {type(e).__name__}: {e}", None
            out, trunc = _truncate(out)
            step.tool_calls.append(ToolCall(c.id, c.name, c.arguments, hits))
            step.tool_results.append(ToolResult(c.id, out, rc, time.monotonic() - tc0, trunc))
            messages.append({"role": "tool", "tool_call_id": c.id, "content": out})
        step.t_end = time.monotonic() - t0
        steps.append(step)
    return {"messages": messages, "steps": steps, "usage": usage, "tokens": tokens or None,
            "stop_reason": stop, "wall_time_s": time.monotonic() - t0, "calls": calls}
