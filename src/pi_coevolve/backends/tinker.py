"""Tinker backend (SPEC.md section 2.2). Auth comes from TINKER_API_KEY, read by the SDK itself.

Written against the `tinker` SDK 0.39.2 public client API (ServiceClient, TrainingClient,
SamplingClient). Every hosted call goes through a `SpendMeter` so a run stops before its cap.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from .base import LossName, SampledSeq, SamplingSpec, SpendMeter, StepMetrics, TrainDatum

logger = logging.getLogger(__name__)


def _import_tinker() -> Any:
    try:
        import tinker  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - exercised only without the extra installed
        raise RuntimeError('the Tinker backend needs the SDK: pip install -e ".[tinker]"') from exc
    return tinker


def build_rl_datum(types: Any, datum: TrainDatum) -> Any:
    """Build one Tinker `Datum` for the `importance_sampling` / `ppo` losses.

    The model sees tokens[:-1] and predicts tokens[1:]. Prompt positions get advantage 0 and
    sampling logprob 0, so only completion tokens carry gradient.
    """
    prompt = list(datum.prompt_token_ids)
    completion = list(datum.completion_token_ids)
    if not prompt or not completion:
        raise ValueError("datum needs a non-empty prompt and completion")
    if len(completion) != len(datum.old_logps):
        raise ValueError("completion and old_logps lengths differ")
    tokens = prompt + completion
    n_prompt_targets = len(prompt) - 1
    return types.Datum(
        model_input=types.ModelInput.from_ints(tokens[:-1]),
        loss_fn_inputs={
            "target_tokens": tokens[1:],
            "logprobs": [0.0] * n_prompt_targets + [float(x) for x in datum.old_logps],
            "advantages": [0.0] * n_prompt_targets + [float(datum.advantage)] * len(completion),
        },
    )


class TinkerSampler:
    def __init__(self, client: Any, name: str, meter: SpendMeter, types: Any) -> None:
        self._client = client
        self.name = name
        self._meter = meter
        self._types = types

    def sample(self, prompt_tokens: list[int], spec: SamplingSpec, n: int = 1) -> list[SampledSeq]:
        self._meter.check(prefill=len(prompt_tokens), sample=spec.max_tokens * n)
        params = self._types.SamplingParams(
            max_tokens=spec.max_tokens,
            temperature=spec.temperature,
            top_p=spec.top_p,
            stop=spec.stop,
        )
        resp = self._client.sample(
            prompt=self._types.ModelInput.from_ints(list(prompt_tokens)),
            num_samples=n,
            sampling_params=params,
        ).result()
        out: list[SampledSeq] = []
        for seq in resp.sequences:
            tokens = [int(t) for t in (seq.tokens or [])]
            logprobs = [float(x) for x in (seq.logprobs or [])]
            out.append(SampledSeq(tokens=tokens, logprobs=logprobs, stop_reason=str(seq.stop_reason)))
        self._meter.record(prefill=len(prompt_tokens), sample=sum(len(s.tokens) for s in out))
        return out

    def compute_logprobs(self, tokens: list[int]) -> list[float | None]:
        self._meter.check(prefill=len(tokens))
        result = self._client.compute_logprobs(self._types.ModelInput.from_ints(list(tokens))).result()
        self._meter.record(prefill=len(tokens))
        return [None if x is None else float(x) for x in result]


class TinkerBackend:
    """LoRA RL on Tinker. `service_factory` is injectable so tests never touch the network."""

    def __init__(
        self,
        base_model: str,
        model_family: str,
        lora_rank: int,
        max_seq_len: int,
        meter: SpendMeter,
        train_mlp: bool = True,
        train_attn: bool = True,
        train_unembed: bool = True,
        service_factory: Callable[[], Any] | None = None,
        sdk: Any | None = None,
    ) -> None:
        self.base_model = base_model
        self.model_family = model_family
        self.lora_rank = int(lora_rank)
        self.max_seq_len = int(max_seq_len)
        self.meter = meter
        self._lora_flags = {"train_mlp": train_mlp, "train_attn": train_attn, "train_unembed": train_unembed}
        self._sdk = sdk
        self._service_factory = service_factory
        self._service: Any = None
        self._training: Any = None
        self._sampler: TinkerSampler | None = None

    @property
    def sdk(self) -> Any:
        if self._sdk is None:
            self._sdk = _import_tinker()
        return self._sdk

    def start(self, *, resume_from: str | None = None) -> None:
        factory = self._service_factory or self.sdk.ServiceClient
        self._service = factory()
        if resume_from:
            self._training = self._service.create_training_client_from_state_with_optimizer(resume_from).result()
        else:
            self._training = self._service.create_lora_training_client(
                base_model=self.base_model, rank=self.lora_rank, **self._lora_flags
            ).result()
        self.refresh_sampler("initial")

    def _require_started(self) -> Any:
        if self._training is None:
            raise RuntimeError("TinkerBackend.start() was not called")
        return self._training

    def sampler(self) -> TinkerSampler:
        if self._sampler is None:
            raise RuntimeError("no sampler yet; call start()")
        return self._sampler

    def refresh_sampler(self, name: str) -> TinkerSampler:
        client = self._require_started().save_weights_and_get_sampling_client().result()
        self._sampler = TinkerSampler(client, name=name, meter=self.meter, types=self.sdk.types)
        return self._sampler

    def train_step(self, batch: list[TrainDatum], *, loss: LossName, learning_rate: float) -> StepMetrics:
        if not batch:
            raise ValueError("train_step called with an empty batch (see SPEC.md 6.3)")
        if loss not in ("importance_sampling", "ppo"):
            raise ValueError(f"unsupported loss {loss!r}")
        too_long = [d for d in batch if d.num_tokens > self.max_seq_len]
        if too_long:
            raise ValueError(f"{len(too_long)} datum(s) exceed max_seq_len={self.max_seq_len}")
        n_tokens = sum(d.num_tokens for d in batch)
        self.meter.check(train=n_tokens)
        training = self._require_started()
        types = self.sdk.types
        data = [build_rl_datum(types, d) for d in batch]
        fb = training.forward_backward(data, loss).result()
        training.optim_step(types.AdamParams(learning_rate=float(learning_rate))).result()
        self.meter.record(train=n_tokens)
        metrics = dict(getattr(fb, "metrics", {}) or {})
        loss_value = metrics.get("loss:sum", metrics.get("loss"))
        return StepMetrics(
            datums=len(batch),
            tokens=n_tokens,
            loss=None if loss_value is None else float(loss_value),
            extra=metrics,
        )

    def save(self, name: str) -> str:
        resp = self._require_started().save_state(name).result()
        return str(getattr(resp, "path", resp))

    def close(self, status: str = "success") -> None:
        """Mark the session finished. Safe to call more than once."""
        service, self._service = self._service, None
        self._training = None
        self._sampler = None
        if service is None:
            return
        try:
            closer = getattr(service, "close", None)
            if closer is not None:
                result = closer(status)
                if hasattr(result, "result"):
                    result.result()
        except Exception as exc:  # pragma: no cover - best effort on shutdown
            logger.warning("Tinker session close failed: %s", exc)
