"""Logprob agreement check (SPEC.md 4.3), run before any training step on a new model or setting.

Samples completions, re-scores prompt + completion with `compute_logprobs` on the same sampler, and
compares the completion positions with the logprobs `sample` returned. For an MoE with looped
layers (Inkling 2 Mini), routing differences between the sampling and scoring paths show up here
as a nonzero gap even though the weights are identical.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .backends.base import Sampler, SamplingSpec


@dataclass
class SampleAgreement:
    prompt_len: int
    sampled: list[float]
    rescored: list[float]

    @property
    def diffs(self) -> list[float]:
        return [abs(a - b) for a, b in zip(self.sampled, self.rescored, strict=True)]

    @property
    def max_abs(self) -> float:
        return max(self.diffs, default=0.0)


@dataclass
class AgreementReport:
    samples: list[SampleAgreement] = field(default_factory=list)
    skipped: int = 0
    mean_abs_tol: float = 0.02
    max_abs_tol: float = 0.5

    @property
    def num_tokens(self) -> int:
        return sum(len(s.diffs) for s in self.samples)

    @property
    def mean_abs(self) -> float:
        n = self.num_tokens
        return sum(sum(s.diffs) for s in self.samples) / n if n else float("nan")

    @property
    def max_abs(self) -> float:
        return max((s.max_abs for s in self.samples), default=float("nan"))

    @property
    def passed(self) -> bool:
        return self.num_tokens > 0 and self.mean_abs < self.mean_abs_tol and self.max_abs <= self.max_abs_tol

    def worst(self) -> SampleAgreement | None:
        return max(self.samples, key=lambda s: s.max_abs, default=None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "samples": len(self.samples),
            "skipped_empty": self.skipped,
            "tokens_compared": self.num_tokens,
            "mean_abs_diff_nats": self.mean_abs,
            "max_abs_diff_nats": self.max_abs,
            "mean_abs_tol_nats": self.mean_abs_tol,
            "max_abs_tol_nats": self.max_abs_tol,
        }


def check_logprob_agreement(
    sampler: Sampler,
    prompts: list[list[int]],
    spec: SamplingSpec,
    mean_abs_tol: float = 0.02,
    max_abs_tol: float = 0.5,
) -> AgreementReport:
    report = AgreementReport(mean_abs_tol=mean_abs_tol, max_abs_tol=max_abs_tol)
    for prompt in prompts:
        seq = sampler.sample(list(prompt), spec, n=1)[0]
        if not seq.tokens:
            report.skipped += 1
            continue
        if len(seq.logprobs) != len(seq.tokens):
            raise ValueError("sampler returned logprobs that do not match the sampled tokens")
        full = list(prompt) + list(seq.tokens)
        scored = sampler.compute_logprobs(full)
        rescored = scored[len(prompt) : len(full)]
        if len(rescored) != len(seq.tokens) or any(x is None for x in rescored):
            raise ValueError("compute_logprobs did not score every completion position")
        report.samples.append(
            SampleAgreement(prompt_len=len(prompt), sampled=list(seq.logprobs), rescored=[float(x) for x in rescored])
        )
    return report
