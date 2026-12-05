"""Trajectory schema for SFT teacher traces and RL rollouts (schema_version 1).

One trajectory = one attempt by one model on one task, start to verifier verdict.
Serialized as one JSON object per line in a ``*.jsonl`` file (see ``io.py``).

Two views of the same attempt are stored side by side:

* ``messages``: the OpenAI chat transcript exactly as the model saw it
  (system, user, assistant with ``tool_calls``, tool results). This is what SFT
  consumes after filtering.
* ``steps``: one entry per assistant turn with timing, the tool calls it made,
  and each tool's output, exit code and duration. This is what the viewer and
  the quality checks read.

``tokens`` is optional and only filled for RL rollouts from a sampler that
returns token ids and logprobs (Tinker / Baseten Loops ``sample`` or a vLLM
capture proxy). Teacher traces from hosted chat APIs leave it ``null``.

The JSON Schema in ``trajectory.schema.json`` is generated from these
dataclasses' shape and checked against them in ``tests/test_traces_schema.py``.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

SCHEMA_VERSION = 1

Family = Literal["swe", "k8s", "sysadmin", "docker"]
Source = Literal["teacher", "rollout", "hand_written"]
Backend = Literal["docker", "dind", "kind", "k3s", "kubeconfig", "local"]


@dataclass
class ToolCall:
    id: str
    name: str  # pi tool names: read | bash | edit | write
    arguments: dict[str, Any]
    blocked_by: list[str] = field(default_factory=list)  # safeagents guard rule ids, empty if allowed


@dataclass
class ToolResult:
    call_id: str
    output: str
    exit_code: int | None = None  # bash only
    duration_s: float = 0.0
    truncated: bool = False


@dataclass
class Step:
    index: int
    t_start: float  # seconds since trajectory start
    t_end: float
    assistant_text: str = ""
    reasoning: str | None = None  # provider reasoning text if returned; never fed to SFT
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    finish_reason: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass
class ModelInfo:
    provider: str  # openai-compatible | tinker | loops | hand_written
    name: str
    base_url: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None


@dataclass
class TaskInfo:
    id: str  # e.g. "k8s/image-pull-typo"
    family: Family
    title: str
    difficulty: str = "medium"
    path: str = ""  # task dir relative to repo root
    instruction: str = ""


@dataclass
class EnvInfo:
    backend: Backend
    image: str | None = None
    cluster: str | None = None  # kind cluster name / kube context
    namespace: str | None = None


@dataclass
class VerifierResult:
    passed: bool
    reward: float
    output: str = ""
    duration_s: float = 0.0
    error: str | None = None  # set when the verifier itself failed to run


@dataclass
class MonitorSnapshot:
    """Output of envs/monitor (kmon) captured before/after the agent ran (k8s tasks)."""

    phase: Literal["before", "after"]
    findings: list[dict[str, Any]]
    summary: str | None = None
    summarizer: str | None = None  # e.g. "rules", "openai:gpt-x", "tinker:Qwen/Qwen3-32B"
    expected_signals_hit: list[str] = field(default_factory=list)
    expected_signals_missed: list[str] = field(default_factory=list)


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0  # estimate from configs price table, not a bill


@dataclass
class TokenTurn:
    turn_index: int
    prompt_token_ids: list[int]
    completion_token_ids: list[int]
    logprobs: list[float]


@dataclass
class Trajectory:
    task: TaskInfo
    model: ModelInfo
    env: EnvInfo
    source: Source
    messages: list[dict[str, Any]]
    steps: list[Step]
    verifier: VerifierResult | None
    usage: Usage = field(default_factory=Usage)
    monitor: list[MonitorSnapshot] = field(default_factory=list)
    tokens: list[TokenTurn] | None = None
    stop_reason: str = "completed"  # completed | max_steps | timeout | error | budget | refused | truncated
    wall_time_s: float = 0.0
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: float = field(default_factory=time.time)
    schema_version: int = SCHEMA_VERSION
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Trajectory":
        if d.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(f"unsupported schema_version {d.get('schema_version')!r}")
        steps = []
        for s in d["steps"]:
            s = dict(s)
            s["tool_calls"] = [ToolCall(**c) for c in s.get("tool_calls", [])]
            s["tool_results"] = [ToolResult(**r) for r in s.get("tool_results", [])]
            steps.append(Step(**s))
        return cls(
            task=TaskInfo(**d["task"]),
            model=ModelInfo(**d["model"]),
            env=EnvInfo(**d["env"]),
            source=d["source"],
            messages=list(d["messages"]),
            steps=steps,
            verifier=VerifierResult(**d["verifier"]) if d.get("verifier") else None,
            usage=Usage(**d.get("usage", {})),
            monitor=[MonitorSnapshot(**m) for m in d.get("monitor", [])],
            tokens=[TokenTurn(**t) for t in d["tokens"]] if d.get("tokens") is not None else None,
            stop_reason=d.get("stop_reason", "completed"),
            wall_time_s=d.get("wall_time_s", 0.0),
            id=d["id"],
            created_at=d["created_at"],
            schema_version=d["schema_version"],
            notes=d.get("notes", ""),
        )

    @property
    def passed(self) -> bool:
        return bool(self.verifier and self.verifier.passed)
