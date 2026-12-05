"""Backend interface shared by every hosted training service (SPEC.md section 2.1)."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Iterable, Literal, Protocol

LossName = Literal["importance_sampling", "ppo"]


@dataclass(frozen=True)
class SamplingSpec:
    """Sampling parameters. SPEC.md 4.2: temperature 1.0, top_p 1.0, no top_k."""

    max_tokens: int
    temperature: float = 1.0
    top_p: float = 1.0
    stop: list[int] | list[str] | str | None = None


@dataclass
class SampledSeq:
    tokens: list[int]
    logprobs: list[float]
    stop_reason: str


@dataclass
class TrainDatum:
    """One trainable turn: the full sequence plus per-completion-token old logprobs and advantage."""

    prompt_token_ids: list[int]
    completion_token_ids: list[int]
    old_logps: list[float]
    advantage: float

    @property
    def num_tokens(self) -> int:
        return len(self.prompt_token_ids) + len(self.completion_token_ids)


@dataclass
class StepMetrics:
    datums: int
    tokens: int
    loss: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class Sampler(Protocol):
    name: str

    def sample(self, prompt_tokens: list[int], spec: SamplingSpec, n: int = 1) -> list[SampledSeq]: ...

    def compute_logprobs(self, tokens: list[int]) -> list[float | None]: ...


class TrainingBackend(Protocol):
    base_model: str
    model_family: str

    def start(self, *, resume_from: str | None = None) -> None: ...

    def sampler(self) -> Sampler: ...

    def refresh_sampler(self, name: str) -> Sampler: ...

    def train_step(self, batch: list[TrainDatum], *, loss: LossName, learning_rate: float) -> StepMetrics: ...

    def save(self, name: str) -> str: ...

    def close(self) -> None: ...


class SpendCapExceeded(RuntimeError):
    """Raised before a hosted call that would take estimated spend past the cap (SPEC.md 10.4)."""


class SpendMeter:
    """Thread-safe token-based spend estimate with a hard cap.

    Prices are USD per 1M tokens. They are estimates from config, not a bill: check the service's
    own usage page for real spend.
    """

    def __init__(
        self,
        cap_usd: float,
        prefill_per_m: float,
        sample_per_m: float,
        train_per_m: float,
    ) -> None:
        if cap_usd <= 0:
            raise ValueError("spend_cap_usd must be > 0 for hosted runs")
        self.cap_usd = float(cap_usd)
        self.prices = {
            "prefill": float(prefill_per_m),
            "sample": float(sample_per_m),
            "train": float(train_per_m),
        }
        self.tokens = {"prefill": 0, "sample": 0, "train": 0}
        self._lock = threading.Lock()

    def _cost(self, kind: str, n_tokens: int) -> float:
        return self.prices[kind] * n_tokens / 1_000_000

    @property
    def spent_usd(self) -> float:
        with self._lock:
            return sum(self._cost(k, v) for k, v in self.tokens.items())

    def check(self, **tokens_by_kind: int) -> None:
        """Raise if recording these tokens (an upper bound) would take spend past the cap."""
        with self._lock:
            current = sum(self._cost(k, v) for k, v in self.tokens.items())
            added = sum(self._cost(k, int(n)) for k, n in tokens_by_kind.items())
        if current + added > self.cap_usd:
            raise SpendCapExceeded(
                f"estimated spend ${current + added:.4f} would exceed cap ${self.cap_usd:.2f} "
                f"(spent so far ${current:.4f})"
            )

    def record(self, **tokens_by_kind: int) -> None:
        with self._lock:
            for k, n in tokens_by_kind.items():
                self.tokens[k] += int(n)

    def to_dict(self) -> dict[str, Any]:
        return {"spent_usd_estimate": round(self.spent_usd, 6), "cap_usd": self.cap_usd, "tokens": dict(self.tokens)}


def datums_from_samples(samples: Iterable[dict[str, Any]]) -> list[TrainDatum]:
    """Convert `training_data.build_training_batch` samples into backend datums.

    Hosted losses compare against the sampler's raw distribution, so every sample must have been
    drawn at temperature 1.0 (SPEC.md 4.2). Anything else is a config error, not a drop.
    """
    out: list[TrainDatum] = []
    for s in samples:
        temp = float(s.get("temperature", 1.0))
        if abs(temp - 1.0) > 1e-6:
            raise ValueError(
                f"hosted training needs temperature 1.0 samples, got {temp} for task {s.get('task_name')}"
            )
        out.append(
            TrainDatum(
                prompt_token_ids=list(s["prompt_token_ids"]),
                completion_token_ids=list(s["completion_token_ids"]),
                old_logps=list(s["old_logps"]),
                advantage=float(s["advantage"]),
            )
        )
    return out
