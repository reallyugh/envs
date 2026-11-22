"""Typed configuration loading for Colab single-GPU and 2xGPU AsyncGRPO recipes."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class RecipeConfig:
    """Loaded YAML recipe with helper accessors for model, harness, LoRA, GRPO, and coevolution."""

    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def model(self) -> dict[str, Any]:
        return self.raw.get("model", {})

    @property
    def harness(self) -> dict[str, Any]:
        return self.raw.get("harness", {})

    @property
    def lora(self) -> dict[str, Any]:
        return self.raw.get("lora", {})

    @property
    def grpo(self) -> dict[str, Any]:
        return self.raw.get("grpo", {})

    @property
    def reward(self) -> dict[str, Any]:
        return self.raw.get("reward", {})

    @property
    def dataset(self) -> dict[str, Any]:
        return self.raw.get("dataset", {})

    @property
    def coevolution(self) -> dict[str, Any]:
        return self.raw.get("coevolution", {})

    @property
    def backend(self) -> dict[str, Any]:
        """Hosted backend block (SPEC.md 2.3). Empty for the local vLLM + Colab recipes."""
        return self.raw.get("backend", {})

    @property
    def model_family(self) -> str:
        return str(self.backend.get("model_family") or self.model.get("family") or "qwen3")

    @property
    def is_hosted(self) -> bool:
        return bool(self.backend.get("kind"))


def load_recipe_config(path: str | Path) -> RecipeConfig:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping in config {path}, got {type(data).__name__}")
    return RecipeConfig(raw=data)
