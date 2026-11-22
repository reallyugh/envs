"""Turn trajectories from several producers into one step list the viewer renders.

Supported inputs (auto-detected, see SCHEMA.md):

* ``schema_version: 1`` trajectories from ``traces/schema.py`` (the SFT teacher / rollout
  generator). Read from ``steps`` so exit codes, durations, guard blocks and kmon monitor
  snapshots show up.
* ``tracecap.v1``: the viewer's own format (OpenAI-style ``messages`` plus ``meta`` and
  ``verifier``). Handy for hand-written traces and other harnesses.
* ``ColabRolloutRecord`` dicts from ``src/pi_coevolve/colab_sandbox.py`` (``turns`` with
  ``assistant_content`` / ``tool_calls`` / ``blocked_tool_calls``). These carry no tool output,
  so the viewer shows calls and the verifier output only.
* A bare OpenAI chat ``messages`` list.

Adding a producer means writing one ``detect`` + ``convert`` pair and adding it to ``_ADAPTERS``.
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

# --------------------------------------------------------------------------- data model

STEP_KINDS = ("instruction", "assistant", "tool_call", "tool_result", "monitor", "verifier")


@dataclass
class Step:
    kind: str
    text: str = ""  # instruction / assistant text / tool output / verifier output
    reasoning: str = ""  # assistant thinking, when the producer kept it
    tool: str = ""  # tool name for tool_call / tool_result
    command: str = ""  # bash command, or a one-line summary of the call's arguments
    args: dict[str, Any] = field(default_factory=dict)
    diff: str = ""  # unified diff for edit/write calls
    exit_code: int | None = None
    stderr: str = ""
    blocked: list[str] = field(default_factory=list)  # guard rule ids that blocked the call
    passed: bool | None = None  # verifier only
    reward: float | None = None  # verifier only
    duration_s: float | None = None  # tool_result / verifier wall time, when recorded
    truncated: bool = False  # the producer cut the tool output

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return {k: v for k, v in d.items() if v not in ("", [], {}, None, False) or k == "kind"}


@dataclass
class Trace:
    id: str
    meta: dict[str, Any]
    steps: list[Step]
    source_path: str = ""

    @property
    def category(self) -> str:
        return str(self.meta.get("category") or "uncategorized")

    @property
    def source(self) -> str:
        return str(self.meta.get("source") or "unknown")

    @property
    def passed(self) -> bool | None:
        return self.meta.get("passed")

    @property
    def outcome(self) -> str:
        return {True: "pass", False: "fail"}.get(self.passed, "unscored")

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Trace":
        return cls(
            id=d["id"],
            meta=dict(d.get("meta") or {}),
            steps=[Step(**s) for s in d.get("steps") or []],
            source_path=d.get("source_path", ""),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "meta": self.meta,
            "steps": [s.to_dict() for s in self.steps],
            "source_path": self.source_path,
        }


# --------------------------------------------------------------------------- redaction

# Videos and PNGs get passed around, so scrub obvious credentials before anything renders.
_SECRET_PATTERNS = [
    re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_\-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}\b"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{16,}"),
    re.compile(
        r"(?i)\b((?:[A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|API_KEY|ACCESS_KEY))\s*[=:]\s*)['\"]?[^\s'\"]{6,}"
    ),
]


def redact(text: str) -> str:
    if not text:
        return text
    for pat in _SECRET_PATTERNS:
        if pat.groups:
            text = pat.sub(lambda m: m.group(1) + "[REDACTED]", text)
        else:
            text = pat.sub("[REDACTED]", text)
    return text


def _redact_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, list):
        return [_redact_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _redact_obj(v) for k, v in obj.items()}
    return obj


# --------------------------------------------------------------------------- helpers


def _text(content: Any) -> str:
    """OpenAI content may be a string or a list of parts."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict):
                parts.append(str(p.get("text") or p.get("content") or ""))
            else:
                parts.append(str(p))
        return "\n".join(x for x in parts if x)
    return str(content)


def _parse_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return {}
        try:
            val = json.loads(raw)
            return val if isinstance(val, dict) else {"value": val}
        except json.JSONDecodeError:
            return {"raw": raw}
    return {"value": raw}


def _first(d: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def _unified(path: str, old: str, new: str) -> str:
    path = path.lstrip("/")
    lines = difflib.unified_diff(
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
        n=2,
    )
    return "".join(lines)


def tool_call_step(name: str, raw_args: Any, blocked: list[str] | None = None) -> Step:
    """Build a tool_call step, deriving a readable command line and a diff where possible.

    Handles pi's tools (read, bash, edit, write) and the common argument spellings other
    harnesses use (str_replace_editor, apply_patch, run_shell_command ...).
    """
    args = _parse_args(raw_args)
    lname = (name or "").lower()
    path = str(_first(args, "path", "file_path", "filePath", "filename", "file") or "")
    command = ""
    diff = ""

    cmd = _first(args, "command", "cmd", "script", "bash")
    if isinstance(cmd, list):
        cmd = " ".join(str(c) for c in cmd)
    if cmd and lname not in ("str_replace_editor",):
        command = str(cmd)

    old = _first(args, "old_string", "oldText", "old_str", "old", "search")
    new = _first(args, "new_string", "newText", "new_str", "new", "replace")
    edits = args.get("edits")
    if isinstance(edits, list) and edits:
        chunks = []
        for e in edits:
            if isinstance(e, dict):
                eo = _first(e, "old_string", "oldText", "old_str", "old") or ""
                en = _first(e, "new_string", "newText", "new_str", "new") or ""
                chunks.append(_unified(path or "file", str(eo), str(en)))
        diff = "".join(chunks)
    elif old is not None or new is not None:
        diff = _unified(path or "file", str(old or ""), str(new or ""))
    elif lname in ("write", "create", "write_file", "create_file") or (
        lname == "str_replace_editor" and args.get("command") == "create"
    ):
        content = _first(args, "content", "file_text", "text", "contents")
        if content is not None:
            diff = _unified(path or "file", "", str(content))
    patch = _first(args, "patch", "diff", "input")
    if not diff and isinstance(patch, str) and ("@@" in patch or "*** Begin Patch" in patch):
        diff = patch

    if not command:
        if path:
            extra = ""
            if lname == "read":
                off, lim = args.get("offset"), args.get("limit")
                if off or lim:
                    extra = f" (offset={off}, limit={lim})"
            command = f"{name} {path}{extra}"
        else:
            command = f"{name} " + json.dumps(args, ensure_ascii=False)[:200]

    return Step(
        kind="tool_call",
        tool=name or "tool",
        command=command,
        args=args,
        diff=diff,
        blocked=list(blocked or []),
    )


# --------------------------------------------------------------------------- adapters

Adapter = tuple[Callable[[Any], bool], Callable[[Any, str], Trace]]


def _is_traces_v1(obj: Any) -> bool:
    """The schema on the traces branch (traces/schema.py, schema_version 1)."""
    return (
        isinstance(obj, dict)
        and obj.get("schema_version") == 1
        and isinstance(obj.get("task"), dict)
        and isinstance(obj.get("steps"), list)
    )


def _monitor_step(snap: dict[str, Any]) -> Step:
    lines = []
    if snap.get("summary"):
        lines.append(str(snap["summary"]).strip())
    for f in snap.get("findings") or []:
        if isinstance(f, dict):
            sev = f.get("severity") or f.get("level") or ""
            obj = f.get("object") or f.get("resource") or f.get("name") or ""
            msg = f.get("message") or f.get("reason") or json.dumps(f, ensure_ascii=False)
            lines.append(" ".join(str(x) for x in (f"[{sev}]" if sev else "", obj, msg) if x))
        else:
            lines.append(str(f))
    hit, miss = snap.get("expected_signals_hit") or [], snap.get("expected_signals_missed") or []
    if hit or miss:
        lines.append(f"expected signals hit: {', '.join(hit) or '-'} | missed: {', '.join(miss) or '-'}")
    return Step(
        kind="monitor",
        tool=f"monitor {snap.get('phase', '')}".strip() + (f" ({snap['summarizer']})" if snap.get("summarizer") else ""),
        text="\n".join(lines) or "(no findings)",
    )


def _convert_traces_v1(obj: dict[str, Any], path: str) -> Trace:
    task, model, env = obj.get("task") or {}, obj.get("model") or {}, obj.get("env") or {}
    v = obj.get("verifier") or None
    usage = obj.get("usage") or {}
    steps: list[Step] = []
    instruction = task.get("instruction") or next(
        (_text(m.get("content")) for m in obj.get("messages") or [] if m.get("role") == "user"), ""
    )
    steps.append(Step(kind="instruction", text=instruction))
    monitors = obj.get("monitor") or []
    steps += [_monitor_step(m) for m in monitors if m.get("phase") == "before"]

    if obj.get("steps"):
        for st in obj["steps"]:
            text = _text(st.get("assistant_text"))
            reasoning = _text(st.get("reasoning"))
            if text.strip() or reasoning.strip():
                steps.append(Step(kind="assistant", text=text, reasoning=reasoning))
            results = {r.get("call_id"): r for r in st.get("tool_results") or []}
            for c in st.get("tool_calls") or []:
                name = str(c.get("name") or "tool")
                steps.append(tool_call_step(name, c.get("arguments", {}), c.get("blocked_by")))
                r = results.pop(c.get("id"), None)
                if r is not None:
                    steps.append(
                        Step(
                            kind="tool_result",
                            tool=name,
                            text=_text(r.get("output")),
                            exit_code=r.get("exit_code"),
                            duration_s=r.get("duration_s"),
                            truncated=bool(r.get("truncated")),
                            blocked=list(c.get("blocked_by") or []),
                        )
                    )
            for r in results.values():  # results without a matching call id
                steps.append(Step(kind="tool_result", text=_text(r.get("output")), exit_code=r.get("exit_code")))
    else:
        steps += [s for s in _messages_to_steps(obj.get("messages") or [], None) if s.kind != "instruction"]

    steps += [_monitor_step(m) for m in monitors if m.get("phase") != "before"]
    source = str(obj.get("source") or "unknown")
    meta: dict[str, Any] = {
        "task": task.get("id") or task.get("title"),
        "title": task.get("title"),
        "category": task.get("family") or "uncategorized",
        "difficulty": task.get("difficulty"),
        "source": source,
        "model": model.get("name") if model.get("provider") in (None, "", model.get("name")) else f"{model.get('provider')} / {model.get('name')}",
        "temperature": model.get("temperature"),
        "harness": "pi",
        "env": " ".join(str(x) for x in (env.get("backend"), env.get("cluster"), env.get("namespace") or env.get("image")) if x),
        "stop_reason": obj.get("stop_reason"),
        "wall_time_s": obj.get("wall_time_s"),
        "cost_usd": usage.get("cost_usd") or None,
        "example": source == "hand_written" or model.get("provider") == "hand_written" or None,
        "note": obj.get("notes") or None,
    }
    if v:
        steps.append(
            Step(
                kind="verifier",
                text=_text(v.get("output")) + (f"\nverifier error: {v['error']}" if v.get("error") else ""),
                passed=v.get("passed"),
                reward=v.get("reward"),
                duration_s=v.get("duration_s"),
            )
        )
        meta["passed"], meta["reward"] = v.get("passed"), v.get("reward")
    meta = {k: val for k, val in meta.items() if val not in (None, "")}
    return Trace(id=str(obj.get("id") or Path(path).stem), meta=meta, steps=steps, source_path=path)


def _is_tracecap(obj: Any) -> bool:
    return isinstance(obj, dict) and (
        str(obj.get("schema", "")).startswith("tracecap.") or ("messages" in obj and "meta" in obj)
    )


def _messages_to_steps(messages: list[dict[str, Any]], instruction: str | None) -> list[Step]:
    steps: list[Step] = []
    if instruction:
        steps.append(Step(kind="instruction", text=instruction))
    names_by_id: dict[str, str] = {}
    seen_instruction = bool(instruction)
    for m in messages:
        role = m.get("role")
        if role == "system":
            continue
        if role == "user":
            text = _text(m.get("content"))
            if not seen_instruction:
                steps.append(Step(kind="instruction", text=text))
                seen_instruction = True
            elif text.strip() and text.strip() != (instruction or "").strip():
                steps.append(Step(kind="instruction", text=text))
            continue
        if role == "assistant":
            text = _text(m.get("content"))
            reasoning = _text(m.get("reasoning") or m.get("reasoning_content") or m.get("thinking"))
            if text.strip() or reasoning.strip():
                steps.append(Step(kind="assistant", text=text, reasoning=reasoning))
            for call in m.get("tool_calls") or []:
                fn = call.get("function") or {}
                name = str(fn.get("name") or call.get("name") or "tool")
                raw = fn.get("arguments", call.get("arguments", call.get("input", {})))
                cid = str(call.get("id") or "")
                if cid:
                    names_by_id[cid] = name
                st = tool_call_step(name, raw, call.get("blocked"))
                steps.append(st)
            continue
        if role == "tool":
            cid = str(m.get("tool_call_id") or "")
            exit_code = m.get("exit_code")
            steps.append(
                Step(
                    kind="tool_result",
                    tool=str(m.get("name") or names_by_id.get(cid, "tool")),
                    text=_text(m.get("content") if "content" in m else m.get("stdout")),
                    stderr=_text(m.get("stderr")),
                    exit_code=int(exit_code) if exit_code is not None else None,
                    blocked=list(m.get("blocked") or []),
                )
            )
    return steps


def _verifier_step(v: dict[str, Any] | None, meta: dict[str, Any]) -> Step | None:
    if not v and meta.get("passed") is None and meta.get("reward") is None:
        return None
    v = v or {}
    reward = _first(v, "reward", "score")
    if reward is None:
        reward = meta.get("reward")
    passed = v.get("passed", meta.get("passed"))
    if passed is None and reward is not None:
        passed = float(reward) >= 1.0
    return Step(
        kind="verifier",
        text=_text(_first(v, "output", "log", "stdout")),
        passed=passed,
        reward=float(reward) if reward is not None else None,
    )


def _convert_tracecap(obj: dict[str, Any], path: str) -> Trace:
    meta = dict(obj.get("meta") or {})
    steps = _messages_to_steps(obj.get("messages") or [], obj.get("instruction"))
    v = _verifier_step(obj.get("verifier"), meta)
    if v:
        steps.append(v)
        meta.setdefault("passed", v.passed)
        if v.reward is not None:
            meta.setdefault("reward", v.reward)
    tid = str(obj.get("id") or Path(path).stem)
    return Trace(id=tid, meta=meta, steps=steps, source_path=path)


def _is_colab_record(obj: Any) -> bool:
    return isinstance(obj, dict) and "turns" in obj and ("env_reward" in obj or "task_name" in obj)


def _convert_colab_record(obj: dict[str, Any], path: str) -> Trace:
    steps: list[Step] = []
    instr = obj.get("instruction")
    steps.append(
        Step(
            kind="instruction",
            text=instr
            or f"(instruction not stored in this rollout record; see tasks/{obj.get('task_name', '?')}/instruction.md)",
        )
    )
    model = ""
    for t in obj.get("turns") or []:
        model = model or str(t.get("model") or "")
        text = _text(t.get("assistant_content"))
        if text.strip():
            steps.append(Step(kind="assistant", text=text))
        for call in t.get("tool_calls") or []:
            fn = call.get("function") or {}
            name = str(fn.get("name") or call.get("name") or "tool")
            steps.append(tool_call_step(name, fn.get("arguments", call.get("arguments", {}))))
        for b in t.get("blocked_tool_calls") or []:
            steps.append(tool_call_step(str(b.get("name") or "tool"), b.get("arguments", {}), b.get("rules") or ["blocked"]))
    reward = obj.get("env_reward")
    meta = {
        "task": obj.get("task_name"),
        "category": obj.get("category") or "swe",
        "source": "rollout",
        "model": model or obj.get("model"),
        "harness": "pi",
        "reward": reward,
        "shaped_reward": obj.get("shaped_reward"),
        "passed": (reward >= 1.0) if isinstance(reward, (int, float)) else None,
        "tool_calls": obj.get("tool_call_count"),
        "blocked_tool_calls": obj.get("blocked_tool_call_count"),
        "timed_out": obj.get("timed_out"),
        "note": "ColabRolloutRecord: tool outputs are not recorded by the capture proxy",
        "example": bool(obj.get("example")),
    }
    steps.append(
        Step(kind="verifier", text=_text(obj.get("verifier_output")), passed=meta["passed"], reward=reward)
    )
    tid = str(obj.get("session_id") or Path(path).stem)
    return Trace(id=tid, meta=meta, steps=steps, source_path=path)


def _is_messages_list(obj: Any) -> bool:
    return isinstance(obj, list) and bool(obj) and all(isinstance(m, dict) and "role" in m for m in obj)


def _convert_messages_list(obj: list[dict[str, Any]], path: str) -> Trace:
    return Trace(
        id=Path(path).stem,
        meta={"source": "unknown", "category": "uncategorized"},
        steps=_messages_to_steps(obj, None),
        source_path=path,
    )


_ADAPTERS: list[Adapter] = [
    (_is_traces_v1, _convert_traces_v1),
    (_is_tracecap, _convert_tracecap),
    (_is_colab_record, _convert_colab_record),
    (_is_messages_list, _convert_messages_list),
]


def normalize(obj: Any, path: str = "<memory>") -> Trace:
    """Convert one parsed trajectory object to a redacted ``Trace``."""
    obj = _redact_obj(obj)
    for detect, convert in _ADAPTERS:
        if detect(obj):
            trace = convert(obj, path)
            trace.id = re.sub(r"[^A-Za-z0-9._\-]+", "_", trace.id)[:120] or "trace"
            return trace
    raise ValueError(f"{path}: unrecognised trajectory format")


_TRACE_SUFFIXES = (".json", ".jsonl", ".jsonl.gz", ".jsonl.zst", ".json.gz")
# Bookkeeping files the trace generator writes next to the traces (traces/STORAGE.md).
_SKIP_NAMES = {"manifest.json", "run.json", "filter_report.json", "INDEX.jsonl", "index.json"}


def _suffix(path: Path) -> str:
    name = path.name
    for suf in sorted(_TRACE_SUFFIXES, key=len, reverse=True):
        if name.endswith(suf):
            return suf
    return path.suffix


def _read_text(path: Path) -> str:
    suf = _suffix(path)
    if suf.endswith(".gz"):
        import gzip  # handles multi-member streams written while a run is in progress

        with gzip.open(path, "rt", encoding="utf-8") as f:
            return f.read()
    if suf.endswith(".zst"):
        try:
            import zstandard
        except ImportError as e:  # optional dependency
            raise RuntimeError(f"{path}: reading .zst needs `pip install zstandard`") from e
        with open(path, "rb") as fh:
            return zstandard.ZstdDecompressor().stream_reader(fh).read().decode("utf-8")
    return path.read_text(encoding="utf-8")


def _iter_objects(path: Path) -> Iterable[Any]:
    """A .json file holds one trajectory (or a list of them); .jsonl(.gz/.zst) holds one per line."""
    text = _read_text(path)
    if ".jsonl" in _suffix(path):
        for i, line in enumerate(text.splitlines()):
            if line.strip():
                yield json.loads(line), f"{path}:{i + 1}"
        return
    data = json.loads(text)
    if isinstance(data, list) and data and all(_is_traces_v1(x) or _is_tracecap(x) or _is_colab_record(x) for x in data):
        for i, x in enumerate(data):
            yield x, f"{path}#{i}"
    else:
        yield data, str(path)


def _dir_files(root: Path) -> list[Path]:
    """Trace files under ``root``. In a run folder that has raw.jsonl*, the derived sft/rl files
    are skipped, since they hold the same attempts again."""
    files = sorted(x for x in root.rglob("*") if x.is_file() and _suffix(x) in _TRACE_SUFFIXES and x.name not in _SKIP_NAMES)
    has_raw = {f.parent for f in files if f.name.startswith("raw.")}
    return [f for f in files if not (f.parent in has_raw and f.name.split(".")[0] in ("sft", "rl"))]


def load_trace(path: str | Path) -> Trace:
    return next(iter(load_traces([path])))


def load_traces(paths: Iterable[str | Path]) -> list[Trace]:
    out: list[Trace] = []
    for p in paths:
        p = Path(p)
        from_dir = p.is_dir()
        for f in _dir_files(p) if from_dir else [p]:
            for obj, label in _iter_objects(f):
                try:
                    out.append(normalize(obj, label))
                except ValueError:
                    if not from_dir:
                        raise
                    # a stray JSON file in a scanned folder isn't fatal
                    import sys

                    print(f"skipping {label}: not a trajectory", file=sys.stderr)
    # keep ids unique so output folders never collide
    seen: dict[str, int] = {}
    for t in out:
        n = seen.get(t.id, 0)
        seen[t.id] = n + 1
        if n:
            t.id = f"{t.id}-{n}"
    return out
