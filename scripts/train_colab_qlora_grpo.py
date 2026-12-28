#!/usr/bin/env python3
"""Colab Single-GPU Phased QLoRA GRPO Trainer.

Trains a LoRA adapter (`r=32, alpha=64, target_modules="all-linear"`) on top of 4-bit NF4
quantized `Qwen/Qwen3.8-27B` (or a smaller dry-run model like `Qwen/Qwen3.5-2B` on Colab T4)
using exact `TrainingTrace` rollouts captured by `CaptureProxyServer` during the Pi rollout phase.

Why phased training on Colab?
  On a single GPU (Colab A100/H100 80GB or T4/L4), running vLLM and the GRPO trainer simultaneously
  causes OOM on 27B models. Phased coevolution runs vLLM -> captures exact engine token IDs +
  processed logprobs -> unloads vLLM -> runs this clipped GRPO update -> reloads vLLM with the
  updated LoRA adapter for the next round.
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys

from pi_coevolve.training_data import (
    NoTrainableSamplesError,
    load_training_batch,
    require_trainable_samples,
)


def lora_attachment_report(model) -> dict:
    """Which modules carry LoRA weights, grouped by module name and by layer."""
    import re
    from collections import Counter

    names = sorted({n.rsplit(".lora_A", 1)[0] for n, _ in model.named_parameters() if ".lora_A" in n})
    by_suffix = Counter(n.rsplit(".", 1)[-1] for n in names)
    layers: dict[int, set[str]] = {}
    for n in names:
        m = re.search(r"\.layers\.(\d+)\.", n)
        if m:
            layers.setdefault(int(m.group(1)), set()).add(n.rsplit(".", 1)[-1])
    attn = {"q_proj", "k_proj", "v_proj", "o_proj"}
    return {
        "count": len(names),
        "by_suffix": dict(sorted(by_suffix.items())),
        "layers_without_attention_lora": sorted(i for i, mods in layers.items() if not mods & attn),
        "modules": names,
    }


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", default="Qwen/Qwen3.8-27B")
    p.add_argument("--traces-jsonl", type=pathlib.Path, required=True, help="Captured Colab rollout traces JSONL")
    p.add_argument("--init-adapter", type=pathlib.Path, default=None, help="Existing LoRA checkpoint to resume from")
    p.add_argument("--output-dir", type=pathlib.Path, required=True, help="Directory to save updated LoRA adapter")
    p.add_argument("--lora-r", type=int, default=32)
    p.add_argument("--lora-alpha", type=int, default=64)
    p.add_argument("--lora-target-modules", default="all-linear")
    p.add_argument("--learning-rate", type=float, default=2e-5)
    p.add_argument("--clip-eps", type=float, default=0.2)
    p.add_argument("--grad-accum-steps", type=int, default=4)
    p.add_argument("--max-seq-len", type=int, default=16384)
    p.add_argument("--epochs", type=int, default=1)
    p.add_argument("--load-in-4bit", action="store_true", default=True)
    p.add_argument("--no-4bit", dest="load_in_4bit", action="store_false")
    p.add_argument("--lora-report", type=pathlib.Path, default=None,
                   help="Write which modules LoRA attached to (JSON). Hybrid full/linear-attention models "
                        "such as Qwen3.5/3.8 may have no q/k/v_proj in their linear-attention layers.")
    p.add_argument("--metrics-out", type=pathlib.Path, default=None)
    return p.parse_args()


def main() -> int:
    args = parse_args()
    if "inkling" in str(args.model).lower():
        # Inkling 2 Mini ships its experts in NVFP4/MXFP8, which bitsandbytes QLoRA cannot train, and
        # LoRA targets on its shared looped layers are undocumented. Train it on Tinker instead.
        print(
            "[colab-grpo] refusing to train an Inkling model locally; use scripts/hosted_rl_loop.py "
            "with configs/hosted_tinker_inkling2_mini.yaml (the Colab path is eval-only for Inkling)",
            file=sys.stderr,
        )
        return 4
    batch = load_training_batch(args.traces_jsonl, max_seq_len=args.max_seq_len)
    samples, trained_groups = batch.samples, batch.trained_groups
    print(
        f"[colab-grpo] loaded {len(samples)} trainable turns across {trained_groups} active task group(s); "
        f"dropped={dict(batch.dropped)}"
    )

    try:
        has_samples = require_trainable_samples(batch)
    except NoTrainableSamplesError as exc:
        print(f"[colab-grpo] ERROR: {exc}", file=sys.stderr)
        return 3
    if not has_samples:
        print("[colab-grpo] no non-zero-advantage groups to train on this round; skipping optimizer step.")
        if args.metrics_out:
            args.metrics_out.parent.mkdir(parents=True, exist_ok=True)
            args.metrics_out.write_text(
                json.dumps({**batch.to_metrics(), "trained_turns": 0, "mean_loss": None}, indent=2),
                encoding="utf-8",
            )
        return 0

    import torch
    import torch.nn.functional as F
    from peft import LoraConfig, PeftModel, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    device = "cuda" if torch.cuda.is_available() else "cpu"
    quant_config = None
    if args.load_in_4bit and device == "cuda":
        quant_config = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.bfloat16,
        )

    print(f"[colab-grpo] loading {args.model} (4bit={quant_config is not None}) on {device} ...")
    tokenizer = AutoTokenizer.from_pretrained(args.model, trust_remote_code=True)
    model = AutoModelForCausalLM.from_pretrained(
        args.model,
        quantization_config=quant_config,
        torch_dtype=torch.bfloat16 if device == "cuda" else torch.float32,
        device_map="auto" if device == "cuda" else None,
        trust_remote_code=True,
    )
    model.config.use_cache = False

    if quant_config is not None:
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    else:
        model.gradient_checkpointing_enable()

    if args.init_adapter and args.init_adapter.exists():
        print(f"[colab-grpo] resuming LoRA adapter from {args.init_adapter}")
        model = PeftModel.from_pretrained(model, str(args.init_adapter), is_trainable=True)
    else:
        target_modules: str | list[str] = args.lora_target_modules
        if target_modules != "all-linear":
            target_modules = [m.strip() for m in target_modules.split(",") if m.strip()]
        lora_cfg = LoraConfig(
            r=args.lora_r,
            lora_alpha=args.lora_alpha,
            target_modules=target_modules,
            lora_dropout=0.0,
            bias="none",
            task_type="CAUSAL_LM",
        )
        model = get_peft_model(model, lora_cfg)

    report = lora_attachment_report(model)
    print(f"[colab-grpo] LoRA attached to {report['count']} modules: {report['by_suffix']}")
    if report["layers_without_attention_lora"]:
        print(f"[colab-grpo] layers with MLP LoRA but no attention LoRA: {report['layers_without_attention_lora']}")
    if args.lora_report:
        args.lora_report.parent.mkdir(parents=True, exist_ok=True)
        args.lora_report.write_text(json.dumps(report, indent=2), encoding="utf-8")

    model.train()
    optimizer = torch.optim.AdamW(
        [p for p in model.parameters() if p.requires_grad],
        lr=args.learning_rate,
    )

    losses: list[float] = []
    optimizer.zero_grad(set_to_none=True)
    step_count = 0

    for epoch in range(args.epochs):
        for idx, sample in enumerate(samples):
            prompt_ids = sample["prompt_token_ids"]
            comp_ids = sample["completion_token_ids"]
            old_logps = torch.tensor(sample["old_logps"], dtype=torch.float32, device=device)
            adv = torch.tensor(sample["advantage"], dtype=torch.float32, device=device)

            full_ids = torch.tensor([prompt_ids + comp_ids], dtype=torch.long, device=device)
            logits = model(input_ids=full_ids).logits[0]  # [seq_len, vocab]

            # Logits predicting completion tokens sit at positions [len(prompt)-1 : len(prompt)+len(comp)-1]
            start = len(prompt_ids) - 1
            end = start + len(comp_ids)
            # vLLM `processed_logprobs` are post-temperature, so score under the same temperature.
            comp_logits = logits[start:end].float() / float(sample["temperature"])
            log_probs = F.log_softmax(comp_logits, dim=-1)
            target_ids = torch.tensor(comp_ids, dtype=torch.long, device=device)
            new_logps = log_probs.gather(-1, target_ids.unsqueeze(-1)).squeeze(-1)

            log_ratio = torch.clamp(new_logps - old_logps, min=-20.0, max=20.0)
            ratio = torch.exp(log_ratio)
            unclipped = ratio * adv
            clipped = torch.clamp(ratio, 1.0 - args.clip_eps, 1.0 + args.clip_eps) * adv
            loss = -torch.minimum(unclipped, clipped).mean()

            if not math.isfinite(float(loss.item())):
                print(f"[colab-grpo] warning: non-finite loss at turn {idx}; skipping", file=sys.stderr)
                continue

            (loss / args.grad_accum_steps).backward()
            losses.append(float(loss.item()))
            step_count += 1

            if step_count % args.grad_accum_steps == 0 or (idx == len(samples) - 1 and epoch == args.epochs - 1):
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                optimizer.step()
                optimizer.zero_grad(set_to_none=True)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(args.output_dir)
    tokenizer.save_pretrained(args.output_dir)

    mean_loss = sum(losses) / len(losses) if losses else None
    print(f"[colab-grpo] saved adapter to {args.output_dir} (turns={len(losses)}, mean_loss={mean_loss})")

    if args.metrics_out:
        args.metrics_out.parent.mkdir(parents=True, exist_ok=True)
        args.metrics_out.write_text(
            json.dumps(
                {
                    **batch.to_metrics(),
                    "trained_turns": len(losses),
                    "mean_loss": mean_loss,
                    "output_dir": str(args.output_dir),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
