"""LoRA merging & multi-harness super-adapter utilities for Qwen/Qwen3.8-27B.

Follows the exact Hugging Face `harness-adapters-at-scale` recipes:
  1. Standalone merge (`merge_adapter_into_base`): merges a Pi LoRA into `Qwen/Qwen3.8-27B`
     on CPU in BF16 using `AutoModelForImageTextToText` + `PeftModel.merge_and_unload()`.
  2. Multi-harness super-adapter (`merge_super_adapter`): concatenates orthogonal LoRA
     adapters along the rank dimension (`combination_type="cat"`) at weight `0.5` each,
     producing a rank `32 * N` super-adapter usable across Pi, OpenCode, and Hermes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence


def merge_adapter_into_base(
    base_model: str,
    adapter_path: str | Path,
    output_dir: str | Path,
    device_map: str = "cpu",
) -> Path:
    """Merge a trained Pi LoRA adapter into the base checkpoint and save standalone BF16 weights."""
    import torch
    from peft import PeftModel
    from transformers import AutoModelForImageTextToText, AutoTokenizer

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    base = AutoModelForImageTextToText.from_pretrained(
        base_model,
        dtype=torch.bfloat16,
        device_map=device_map,
    )
    merged = PeftModel.from_pretrained(base, str(adapter_path)).merge_and_unload()
    merged.save_pretrained(out)
    AutoTokenizer.from_pretrained(str(adapter_path)).save_pretrained(out)
    return out


def merge_super_adapter(
    base_model: str,
    adapter_paths: Sequence[str | Path],
    output_dir: str | Path,
    weight: float = 0.5,
    adapter_names: Sequence[str] | None = None,
) -> Path:
    """Concatenate multiple orthogonal harness LoRA adapters using PEFT `combination_type='cat'`."""
    import torch
    from peft import PeftModel
    from transformers import AutoModelForImageTextToText, AutoTokenizer

    if len(adapter_paths) < 2:
        raise ValueError("Need at least 2 adapter paths to build a super-adapter")

    names = list(adapter_names) if adapter_names else [f"harness_{i}" for i in range(len(adapter_paths))]
    if len(names) != len(adapter_paths):
        raise ValueError("adapter_names length must match adapter_paths length")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    base = AutoModelForImageTextToText.from_pretrained(
        base_model,
        dtype=torch.bfloat16,
        device_map="cpu",
    )
    model = PeftModel.from_pretrained(base, str(adapter_paths[0]), adapter_name=names[0])
    for path, name in zip(adapter_paths[1:], names[1:], strict=True):
        model.load_adapter(str(path), adapter_name=name)

    model.add_weighted_adapter(
        adapters=names,
        weights=[weight] * len(names),
        adapter_name="super",
        combination_type="cat",
    )
    model.set_adapter("super")
    model.save_pretrained(out, selected_adapters=["super"])
    AutoTokenizer.from_pretrained(str(adapter_paths[0])).save_pretrained(out)
    return out
