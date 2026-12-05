"""Build a backend and spend meter from a recipe's `backend:` block (SPEC.md 2.3)."""

from __future__ import annotations

from typing import Any

from .base import SpendMeter


def meter_from_config(backend_cfg: dict[str, Any]) -> SpendMeter:
    prices = backend_cfg.get("prices_per_m_tokens") or {}
    missing = [k for k in ("prefill", "sample", "train") if k not in prices]
    if missing:
        raise ValueError(f"backend.prices_per_m_tokens is missing {missing}; the spend cap needs them")
    return SpendMeter(
        cap_usd=float(backend_cfg.get("spend_cap_usd", 0)),
        prefill_per_m=float(prices["prefill"]),
        sample_per_m=float(prices["sample"]),
        train_per_m=float(prices["train"]),
    )


def backend_from_config(cfg: Any, **overrides: Any) -> Any:
    """Return an unstarted backend for `cfg` (a `RecipeConfig`)."""
    bcfg = cfg.backend
    kind = bcfg.get("kind")
    if kind == "tinker":
        from .tinker import TinkerBackend

        kwargs = dict(
            base_model=str(bcfg["base_model"]),
            model_family=cfg.model_family,
            lora_rank=int(bcfg.get("lora_rank", 32)),
            max_seq_len=int(bcfg.get("max_seq_len", 32768)),
            meter=meter_from_config(bcfg),
            train_mlp=bool(bcfg.get("train_mlp", True)),
            train_attn=bool(bcfg.get("train_attn", True)),
            train_unembed=bool(bcfg.get("train_unembed", True)),
        )
        kwargs.update(overrides)
        return TinkerBackend(**kwargs)
    if kind == "loops":
        raise NotImplementedError("the Baseten Loops backend is specified in SPEC.md 2.2 but not built yet")
    raise ValueError(f"unknown backend.kind {kind!r}")
