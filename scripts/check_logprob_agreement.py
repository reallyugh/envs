#!/usr/bin/env python3
"""Run the SPEC.md 4.3 logprob agreement check against the hosted sampler (costs a little).

Renders each task's instruction with the model family's renderer, samples short completions at the
config's temperature, re-scores them and compares. Prints an estimate first and does nothing
billable without --confirm. Exit code 0 = pass, 1 = fail, 2 = not run.
"""

from __future__ import annotations

import argparse
import json
import sys
from itertools import cycle, islice
from pathlib import Path

from pi_coevolve.backends.base import SamplingSpec
from pi_coevolve.backends.factory import backend_from_config
from pi_coevolve.config import load_recipe_config
from pi_coevolve.logprob_check import check_logprob_agreement
from pi_coevolve.shim import make_render_adapter
from pi_coevolve.validation import discover_harbor_tasks


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, default=Path("configs/hosted_tinker_inkling2_mini.yaml"))
    p.add_argument("--samples", type=int, default=None)
    p.add_argument("--max-tokens", type=int, default=None)
    p.add_argument("--confirm", action="store_true", help="Actually call the hosted sampler")
    p.add_argument("--report-out", type=Path, default=None)
    args = p.parse_args()

    cfg = load_recipe_config(args.config)
    bcfg = cfg.backend
    if bcfg.get("kind") != "tinker":
        print("[logprob-check] only backend.kind: tinker is implemented", file=sys.stderr)
        return 2
    check_cfg = cfg.raw.get("logprob_check", {})
    n = int(args.samples or check_cfg.get("samples", 16))
    max_tokens = int(args.max_tokens or check_cfg.get("max_tokens", 256))

    adapter = make_render_adapter(cfg.model_family, cfg.model.get("reasoning_effort"))
    tasks = discover_harbor_tasks(Path(str(cfg.dataset.get("local_tasks_dir", "tasks"))))
    if not tasks:
        print("[logprob-check] no tasks found to build prompts from", file=sys.stderr)
        return 2
    prompts = []
    for tdir in islice(cycle(tasks), n):
        instruction = (tdir / "instruction.md").read_text(encoding="utf-8")
        ids, _parser = adapter.render([{"role": "user", "content": instruction}], None)
        prompts.append(ids)

    prices = bcfg.get("prices_per_m_tokens") or {}
    prompt_tokens = sum(len(x) for x in prompts)
    est = (
        float(prices.get("prefill", 0)) * (2 * prompt_tokens + n * max_tokens)
        + float(prices.get("sample", 0)) * n * max_tokens
    ) / 1_000_000
    print(
        f"[logprob-check] model={bcfg.get('base_model')} samples={n} max_tokens={max_tokens} "
        f"prompt_tokens={prompt_tokens} estimated_max_cost=${est:.4f} (cap ${bcfg.get('spend_cap_usd')})"
    )
    if not args.confirm:
        print("[logprob-check] dry run; pass --confirm to sample on the hosted service")
        return 2

    backend = backend_from_config(cfg)
    try:
        backend.start()
        spec = SamplingSpec(
            max_tokens=max_tokens,
            temperature=float(cfg.grpo.get("temperature", 1.0)),
            top_p=float(cfg.grpo.get("top_p", 1.0)),
            stop=adapter.stop(),
        )
        report = check_logprob_agreement(
            backend.sampler(),
            prompts,
            spec,
            mean_abs_tol=float(check_cfg.get("mean_abs_tol_nats", 0.02)),
            max_abs_tol=float(check_cfg.get("max_abs_tol_nats", 0.5)),
        )
    finally:
        backend.close()

    out = {**report.to_dict(), "spend": backend.meter.to_dict()}
    print(json.dumps(out, indent=2))
    if not report.passed and report.worst() is not None:
        worst = report.worst()
        print("[logprob-check] worst sample, sampled vs rescored:")
        print(json.dumps({"sampled": worst.sampled, "rescored": worst.rescored}))
    if args.report_out:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(json.dumps(out, indent=2), encoding="utf-8")
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
