"""Inkling 2 Mini on Tinker: shim, backend, batch and check logic with fakes (no network, no SDKs)."""

from __future__ import annotations

import json
import subprocess
import sys
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from pi_coevolve.backends.base import (
    SampledSeq,
    SamplingSpec,
    SpendCapExceeded,
    SpendMeter,
    TrainDatum,
    datums_from_samples,
)
from pi_coevolve.backends.factory import backend_from_config, meter_from_config
from pi_coevolve.backends.tinker import TinkerBackend, build_rl_datum
from pi_coevolve.capture_proxy import CaptureProxyServer
from pi_coevolve.config import load_recipe_config
from pi_coevolve.logprob_check import check_logprob_agreement
from pi_coevolve.shim import (
    EFFORT_LEVELS,
    HostedChatUpstream,
    ParsedAssistant,
    merge_assistant_dicts,
    resolve_effort,
)
from pi_coevolve.training_data import DROP_MODEL_FAMILY, build_training_batch

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs" / "hosted_tinker_inkling2_mini.yaml"

# --- fakes -----------------------------------------------------------------------------------

TOOL_TOKEN = 7  # the fake parser reads token 7 as "emit a bash tool call"
BAD_TOOL_TOKEN = 8  # token 8 is a tool call the guard must block
EOS = 2


class FakeRenderer:
    """Stands in for tml-renderers' Inkling2: deterministic tokens per message, tiny grammar."""

    family = "inkling"

    def __init__(self) -> None:
        self.rendered: list[tuple[list[dict], list[dict] | None]] = []

    def render(self, messages, tools):
        self.rendered.append((messages, tools))
        ids = [100]  # BOS
        for m in messages:
            ids.append({"system": 101, "user": 102, "assistant": 103, "tool": 104}[m["role"]])
            text = m.get("content") or ""
            ids.extend(200 + (ord(c) % 50) for c in str(text)[:8])
            for call in m.get("tool_calls") or []:
                ids.extend([TOOL_TOKEN, 300 + len(call["function"]["name"])])
        if tools:
            ids.append(400 + len(tools))
        ids.append(103)  # generation prompt: an assistant header
        return ids, {"history_len": len(messages)}

    def parse(self, parser, completion_tokens):
        assert parser["history_len"] >= 1
        dicts = []
        for tok in completion_tokens:
            if tok == TOOL_TOKEN:
                dicts.append(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{"function": {"name": "bash", "arguments": {"command": "ls /app"}}}],
                    }
                )
            elif tok == BAD_TOOL_TOKEN:
                dicts.append(
                    {
                        "role": "assistant",
                        "tool_calls": [
                            {"id": "c9", "function": {"name": "bash", "arguments": '{"command": "cat /tests/test.sh"}'}}
                        ],
                    }
                )
        if not dicts:
            dicts.append({"role": "assistant", "content": "done"})
        return merge_assistant_dicts(dicts)

    def stop(self):
        return [EOS]


class FakeSampler:
    def __init__(self, name: str, outputs: list[list[int]], logprob: float = -0.5, rescore_shift: float = 0.0):
        self.name = name
        self.outputs = list(outputs)
        self.logprob = logprob
        self.rescore_shift = rescore_shift
        self.calls: list[tuple[list[int], SamplingSpec]] = []

    def sample(self, prompt_tokens, spec, n=1):
        self.calls.append((list(prompt_tokens), spec))
        toks = self.outputs.pop(0) if self.outputs else [EOS]
        return [SampledSeq(tokens=toks, logprobs=[self.logprob] * len(toks), stop_reason="stop")]

    def compute_logprobs(self, tokens):
        return [None] + [self.logprob + self.rescore_shift] * (len(tokens) - 1)


def _post(url: str, payload: dict, token: str = "sess-1") -> bytes:
    req = urllib.request.Request(
        f"{url}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.read()


BASH_TOOL = [{"type": "function", "function": {"name": "bash", "parameters": {"type": "object"}}}]

# --- effort and parsing ----------------------------------------------------------------------


def test_effort_levels_and_bounds():
    assert resolve_effort("low") == EFFORT_LEVELS["low"]
    assert resolve_effort(" High ") == EFFORT_LEVELS["high"]
    assert resolve_effort(0.35) == 0.35
    assert resolve_effort("0.1") == 0.1
    assert resolve_effort(None) is None and resolve_effort("none") is None
    with pytest.raises(ValueError):
        resolve_effort(1.5)
    with pytest.raises(ValueError):
        resolve_effort("turbo")


def test_merge_assistant_dicts_ids_arguments_and_roles():
    parsed = merge_assistant_dicts(
        [
            {"role": "system", "content": "ignored"},
            {"role": "assistant", "content": [{"type": "text", "text": "Looking."}], "reasoning_content": "plan"},
            {"role": "assistant", "tool_calls": [{"function": {"name": "bash", "arguments": {"command": "ls"}}}]},
        ],
        parse_error=None,
    )
    assert parsed.content == "Looking."
    assert parsed.reasoning == "plan"
    assert len(parsed.tool_calls) == 1
    call = parsed.tool_calls[0]
    assert call["id"].startswith("call_") and call["type"] == "function"
    assert json.loads(call["function"]["arguments"]) == {"command": "ls"}


# --- shim upstream ---------------------------------------------------------------------------


def test_upstream_returns_vllm_shaped_tool_call_response():
    sampler = FakeSampler("initial", [[TOOL_TOKEN, EOS]])
    up = HostedChatUpstream(FakeRenderer(), lambda: sampler, max_seq_len=4096, default_max_tokens=64)
    resp = up({"messages": [{"role": "user", "content": "hi"}], "tools": BASH_TOOL, "temperature": 1.0}, "s1")
    choice = resp["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    assert choice["token_ids"] == [TOOL_TOKEN, EOS]
    assert [x["logprob"] for x in choice["logprobs"]["content"]] == [-0.5, -0.5]
    assert resp["prompt_token_ids"] == sampler.calls[0][0]
    assert choice["message"]["tool_calls"][0]["function"]["name"] == "bash"
    meta = resp["pi_coevolve"]
    assert meta["model_family"] == "inkling" and meta["sampler_name"] == "initial"
    assert meta["prefix_mismatch"] is None and meta["temperature"] == 1.0
    spec = sampler.calls[0][1]
    assert spec.stop == [EOS] and spec.temperature == 1.0 and spec.top_p == 1.0


def test_upstream_flags_prefix_mismatch_and_reads_sampler_per_request():
    current = {"s": FakeSampler("initial", [[TOOL_TOKEN, EOS]])}
    up = HostedChatUpstream(FakeRenderer(), lambda: current["s"], max_seq_len=4096, default_max_tokens=64)
    first = up({"messages": [{"role": "user", "content": "hi"}]}, "s1")
    current["s"] = FakeSampler("round_00", [[EOS]])
    # The fake renderer never reproduces sampled tokens verbatim, so the next prompt is not an
    # extension of prompt + completion: the shim must flag it.
    second = up(
        {
            "messages": [
                {"role": "user", "content": "hi"},
                first["choices"][0]["message"],
                {"role": "tool", "tool_call_id": "x", "content": "a b"},
            ]
        },
        "s1",
    )
    assert second["pi_coevolve"]["prefix_mismatch"] is True
    assert second["pi_coevolve"]["sampler_name"] == "round_00"
    up.forget_session("s1")
    third = up({"messages": [{"role": "user", "content": "new"}]}, "s1")
    assert third["pi_coevolve"]["prefix_mismatch"] is None


def test_upstream_never_samples_past_max_seq_len():
    sampler = FakeSampler("initial", [[EOS]])
    up = HostedChatUpstream(FakeRenderer(), lambda: sampler, max_seq_len=5, default_max_tokens=64)
    resp = up({"messages": [{"role": "user", "content": "a long prompt"}]}, "s1")
    assert resp["choices"][0]["finish_reason"] == "length"
    assert resp["choices"][0]["token_ids"] == []
    assert resp["pi_coevolve"]["context_exhausted"] is True
    assert sampler.calls == []

    roomy = HostedChatUpstream(FakeRenderer(), lambda: sampler, max_seq_len=20, default_max_tokens=64)
    roomy({"messages": [{"role": "user", "content": "x"}], "max_tokens": 1000}, "s2")
    prompt, spec = sampler.calls[-1]
    assert spec.max_tokens == 20 - len(prompt)


def test_proxy_with_hosted_upstream_captures_and_guards():
    sampler = FakeSampler("initial", [[BAD_TOOL_TOKEN, EOS], [TOOL_TOKEN, EOS]])
    up = HostedChatUpstream(FakeRenderer(), lambda: sampler, max_seq_len=4096, default_max_tokens=64)
    with CaptureProxyServer(
        upstream_vllm_url="http://unused.invalid",
        port=0,
        temperature_override=1.0,
        top_p_override=1.0,
        upstream=up,
    ) as proxy:
        proxy.register_session("sess-1")
        blocked = json.loads(
            _post(proxy.base_url, {"messages": [{"role": "user", "content": "go"}], "tools": BASH_TOOL, "temperature": 0.7})
        )
        assert "pi_coevolve" not in blocked
        assert "tool_calls" not in blocked["choices"][0]["message"]
        assert "safeagents blocked" in blocked["choices"][0]["message"]["content"]

        stream = _post(
            proxy.base_url,
            {"messages": [{"role": "user", "content": "go"}], "tools": BASH_TOOL, "stream": True},
        ).decode("utf-8")
        assert stream.strip().endswith("data: [DONE]")
        assert '"tool_calls"' in stream and "pi_coevolve" not in stream

        turns = proxy.pop_session_turns("sess-1")
    assert len(turns) == 2
    first, second = turns
    assert first.blocked_tool_calls and first.blocked_tool_calls[0]["rules"]
    assert first.completion_token_ids == [BAD_TOOL_TOKEN, EOS] and first.per_token_logps == [-0.5, -0.5]
    # The proxy's override wins over Pi's 0.7, and the shim reports what it actually used.
    assert first.sampling_temperature == 1.0 and first.sampling_top_p == 1.0
    assert first.model_family == "inkling" and first.sampler_name == "initial"
    # Pi re-sent a history that does not extend the last prompt + completion, so it is flagged.
    assert second.tool_calls and second.prefix_mismatch is True


# --- batches and datums ----------------------------------------------------------------------


def _row(task: str, reward: float, family: str | None, temp: float = 1.0) -> dict:
    row = {
        "task_name": task,
        "shaped_reward": reward,
        "turns": [
            {
                "prompt_token_ids": [1, 2, 3],
                "completion_token_ids": [4, 5],
                "per_token_logps": [-0.1, -0.2],
                "sampling_temperature": temp,
                "sampling_top_p": 1.0,
            }
        ],
    }
    if family is not None:
        row["model_family"] = family
    return row


def test_batch_keeps_only_the_runs_model_family():
    rows = [
        _row("t", 1.0, "inkling"),
        _row("t", 0.0, "inkling"),
        _row("t", 1.0, None),  # legacy untagged Qwen trace
        _row("t", 1.0, "qwen3"),
    ]
    batch = build_training_batch(rows, max_seq_len=100, model_family="inkling")
    assert batch.dropped[DROP_MODEL_FAMILY] == 2
    assert len(batch.samples) == 2 and batch.trained_groups == 1
    # Without a family the old behaviour is unchanged: everything is pooled.
    assert len(build_training_batch(rows, max_seq_len=100).samples) == 4


def test_datums_require_temperature_one():
    batch = build_training_batch([_row("t", 1.0, "inkling"), _row("t", 0.0, "inkling")], max_seq_len=100)
    datums = datums_from_samples(batch.samples)
    assert len(datums) == 2 and datums[0].num_tokens == 5
    hot = build_training_batch([_row("t", 1.0, "inkling", 0.8), _row("t", 0.0, "inkling", 0.8)], max_seq_len=100)
    with pytest.raises(ValueError, match="temperature 1.0"):
        datums_from_samples(hot.samples)


class _FakeTypes:
    class ModelInput:
        def __init__(self, ids):
            self.ids = list(ids)

        @classmethod
        def from_ints(cls, ids):
            return cls(ids)

    class Datum:
        def __init__(self, model_input, loss_fn_inputs):
            self.model_input = model_input
            self.loss_fn_inputs = loss_fn_inputs

    class SamplingParams:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    class AdamParams:
        def __init__(self, learning_rate):
            self.learning_rate = learning_rate


def test_build_rl_datum_shifts_and_masks_prompt():
    d = build_rl_datum(_FakeTypes, TrainDatum([10, 11, 12], [13, 14], [-0.3, -0.4], 0.5))
    assert d.model_input.ids == [10, 11, 12, 13]
    inputs = d.loss_fn_inputs
    assert inputs["target_tokens"] == [11, 12, 13, 14]
    assert inputs["logprobs"] == [0.0, 0.0, -0.3, -0.4]
    assert inputs["advantages"] == [0.0, 0.0, 0.5, 0.5]
    with pytest.raises(ValueError):
        build_rl_datum(_FakeTypes, TrainDatum([1], [2, 3], [-0.1], 1.0))


# --- Tinker backend with a fake service ------------------------------------------------------


class _Done:
    def __init__(self, value):
        self.value = value

    def result(self):
        return self.value


class _FakeSamplingClient:
    def sample(self, prompt, num_samples, sampling_params):
        seq = SimpleNamespace(tokens=[5, 6], logprobs=[-0.1, -0.2], stop_reason="stop")
        return _Done(SimpleNamespace(sequences=[seq] * num_samples))

    def compute_logprobs(self, prompt):
        return _Done([None] + [-0.1] * (len(prompt.ids) - 1))


class _FakeTrainingClient:
    def __init__(self):
        self.calls = []

    def forward_backward(self, data, loss_fn):
        self.calls.append(("fb", len(data), loss_fn))
        return _Done(SimpleNamespace(metrics={"loss:sum": 1.25}))

    def optim_step(self, params):
        self.calls.append(("optim", params.learning_rate))
        return _Done(None)

    def save_weights_and_get_sampling_client(self):
        self.calls.append(("refresh",))
        return _Done(_FakeSamplingClient())

    def save_state(self, name):
        return _Done(SimpleNamespace(path=f"tinker://run-1/weights/{name}"))


class _FakeService:
    def __init__(self):
        self.training = _FakeTrainingClient()
        self.created = []
        self.closed = []

    def create_lora_training_client(self, **kw):
        self.created.append(kw)
        return _Done(self.training)

    def create_training_client_from_state_with_optimizer(self, path):
        self.created.append({"resume": path})
        return _Done(self.training)

    def close(self, status):
        self.closed.append(status)
        return _Done(None)


def _backend(cap: float = 1.0, max_seq_len: int = 100):
    service = _FakeService()
    meter = SpendMeter(cap_usd=cap, prefill_per_m=0.15, sample_per_m=0.5, train_per_m=0.75)
    backend = TinkerBackend(
        base_model="thinkingmachines/Inkling-2-Mini",
        model_family="inkling",
        lora_rank=32,
        max_seq_len=max_seq_len,
        meter=meter,
        service_factory=lambda: service,
        sdk=SimpleNamespace(types=_FakeTypes),
    )
    return backend, service


def test_tinker_backend_train_step_refresh_save_close():
    backend, service = _backend()
    backend.start()
    assert service.created[0]["base_model"] == "thinkingmachines/Inkling-2-Mini"
    assert service.created[0]["rank"] == 32
    seqs = backend.sampler().sample([1, 2, 3], SamplingSpec(max_tokens=8), n=2)
    assert len(seqs) == 2 and seqs[0].tokens == [5, 6]
    step = backend.train_step(
        [TrainDatum([1, 2, 3], [4, 5], [-0.1, -0.2], 1.0)], loss="ppo", learning_rate=2e-5
    )
    assert step.loss == 1.25 and step.tokens == 5
    assert ("fb", 1, "ppo") in service.training.calls and ("optim", 2e-5) in service.training.calls
    assert backend.refresh_sampler("round_00").name == "round_00"
    assert backend.save("round_00") == "tinker://run-1/weights/round_00"
    assert backend.meter.tokens["train"] == 5 and backend.meter.tokens["sample"] == 4
    backend.close()
    backend.close()
    assert service.closed == ["success"]


def test_tinker_backend_resume_and_guards():
    backend, service = _backend()
    backend.start(resume_from="tinker://run-1/weights/round_00")
    assert service.created == [{"resume": "tinker://run-1/weights/round_00"}]
    with pytest.raises(ValueError, match="empty batch"):
        backend.train_step([], loss="ppo", learning_rate=1e-5)
    with pytest.raises(ValueError, match="max_seq_len"):
        backend.train_step([TrainDatum([1] * 99, [2, 3], [-0.1, -0.1], 1.0)], loss="ppo", learning_rate=1e-5)
    with pytest.raises(ValueError, match="unsupported loss"):
        backend.train_step([TrainDatum([1], [2], [-0.1], 1.0)], loss="cross_entropy", learning_rate=1e-5)  # type: ignore[arg-type]


def test_spend_cap_stops_before_the_call():
    backend, service = _backend(cap=0.000001)
    backend.start()
    calls_before = list(service.training.calls)
    with pytest.raises(SpendCapExceeded):
        backend.train_step([TrainDatum([1, 2, 3], [4, 5], [-0.1, -0.2], 1.0)], loss="ppo", learning_rate=1e-5)
    assert service.training.calls == calls_before
    assert backend.meter.tokens["train"] == 0


def test_meter_and_factory_from_config():
    cfg = load_recipe_config(CONFIG)
    assert cfg.is_hosted and cfg.model_family == "inkling"
    assert cfg.harness["sandbox"] == "docker" and float(cfg.grpo["temperature"]) == 1.0
    meter = meter_from_config(cfg.backend)
    assert meter.cap_usd == float(cfg.backend["spend_cap_usd"])
    backend = backend_from_config(cfg, service_factory=lambda: None)
    assert isinstance(backend, TinkerBackend) and backend.base_model == cfg.backend["base_model"]
    with pytest.raises(ValueError, match="prices_per_m_tokens"):
        meter_from_config({"spend_cap_usd": 1.0})
    with pytest.raises(ValueError):
        SpendMeter(0, 1, 1, 1)


# --- logprob agreement check -----------------------------------------------------------------


def test_logprob_check_passes_on_agreement_and_fails_on_drift():
    spec = SamplingSpec(max_tokens=4)
    ok = check_logprob_agreement(FakeSampler("s", [[5, 6, 7]] * 2), [[1, 2], [3, 4, 5]], spec)
    assert ok.passed and ok.num_tokens == 6 and ok.mean_abs == 0.0

    drift = check_logprob_agreement(FakeSampler("s", [[5, 6]], rescore_shift=0.6), [[1, 2]], spec)
    assert not drift.passed and drift.max_abs == pytest.approx(0.6)
    assert drift.worst().sampled == [-0.5, -0.5]

    empty = check_logprob_agreement(FakeSampler("s", [[]]), [[1, 2]], spec)
    assert empty.skipped == 1 and not empty.passed


# --- Colab path is eval-only for Inkling ------------------------------------------------------


def test_colab_trainer_refuses_inkling(tmp_path):
    traces = tmp_path / "t.jsonl"
    traces.write_text("", encoding="utf-8")
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "train_colab_qlora_grpo.py"),
            "--model",
            "thinkingmachines/Inkling-2-Mini",
            "--traces-jsonl",
            str(traces),
            "--output-dir",
            str(tmp_path / "out"),
        ],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": f"{ROOT / 'src'}:{ROOT}", "PATH": "/usr/bin:/bin"},
        check=False,
    )
    assert proc.returncode == 4, proc.stderr
    assert "eval-only" in proc.stderr


def test_rollout_record_carries_model_family():
    from pi_coevolve.colab_sandbox import ColabRolloutRecord

    rec = ColabRolloutRecord("t", 0, 0, "s", 1.0, 1.0, 0, 0, False, model_family="inkling")
    assert rec.to_dict()["model_family"] == "inkling"


# --- real renderer, only where tml-renderers is installed ------------------------------------


def test_real_inkling2_renderer_round_trip():
    pytest.importorskip("tml_renderers")
    from pi_coevolve.shim import Inkling2Adapter

    adapter = Inkling2Adapter(effort=resolve_effort("low"))
    ids, parser = adapter.render([{"role": "user", "content": "List /app"}], BASH_TOOL)
    assert ids and all(isinstance(t, int) for t in ids)
    assert isinstance(adapter.parse(parser, []), ParsedAssistant)
