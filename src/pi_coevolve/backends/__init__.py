"""Hosted training and sampling backends (SPEC.md section 2).

No module outside this package imports a hosted SDK directly.
"""

from .base import (
    SampledSeq,
    Sampler,
    SamplingSpec,
    SpendCapExceeded,
    SpendMeter,
    StepMetrics,
    TrainDatum,
    TrainingBackend,
    datums_from_samples,
)

__all__ = [
    "SampledSeq",
    "Sampler",
    "SamplingSpec",
    "SpendCapExceeded",
    "SpendMeter",
    "StepMetrics",
    "TrainDatum",
    "TrainingBackend",
    "datums_from_samples",
]
