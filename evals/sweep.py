"""Run several models x reasoning efforts on the same split, under one total spend cap.

    python -m evals.sweep evals/sweep.example.json --dry-run
    TINKER_API_KEY=... python -m evals.sweep my-sweep.json

Config (see sweep.example.json): ``runs_root``, ``max_usd_total``, ``defaults`` (any
evals.run option, e.g. split and reps) and ``models``: each with ``name``, ``provider``,
``model`` and optional ``base_url``, ``api_key_env``, ``efforts`` (list; omit for none) and
per-model overrides. Each model x effort goes to <runs_root>/<name>-<effort>/. Runs resume,
so a sweep can be re-run after an interruption. The sweep stops before a run whose cap would
exceed what is left of the total, then writes <runs_root>/INDEX.md.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from evals import report, run

FLAG = {"base_url": "--base-url", "api_key_env": "--api-key-env", "max_steps": "--max-steps", "max_tokens": "--max-tokens",
        "effort_style": "--effort-style", "expect_served_model": "--expect-served-model", "price_in": "--price-in",
        "price_out": "--price-out", "tool_protocol": "--tool-protocol", "k8s_settle": "--k8s-settle"}


def plan(cfg: dict) -> list[tuple[Path, list[str], float]]:
    root = Path(cfg.get("runs_root", "runs"))
    defaults = cfg.get("defaults", {})
    out = []
    for m in cfg["models"]:
        for effort in m.get("efforts") or [None]:
            opts = {**defaults, **{k: v for k, v in m.items() if k not in ("name", "efforts")}}
            d = root / (f"{m['name']}-{effort}" if effort else m["name"])
            argv = ["--policy", "model", "--out", str(d)]
            if effort:
                argv += ["--effort", effort]
            for k, v in opts.items():
                if k in ("family", "task"):
                    for x in (v if isinstance(v, list) else [v]):
                        argv += [f"--{k}", str(x)]
                elif v is not None:
                    argv += [FLAG.get(k, "--" + k.replace("_", "-")), str(v)]
            out.append((d, argv, float(opts.get("max_usd", 3.0))))
    return out


def spent(d: Path) -> float:
    p = d / "run.json"
    return json.loads(p.read_text()).get("estimated_spend_usd", 0.0) if p.exists() else 0.0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evals.sweep", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config")
    ap.add_argument("--dry-run", action="store_true", help="print the runs and their caps, run nothing")
    args = ap.parse_args(argv)
    cfg = json.loads(Path(args.config).read_text())
    total = float(cfg.get("max_usd_total", 10.0))
    runs = plan(cfg)
    used = sum(spent(d) for d, _, _ in runs)
    for d, argv_, cap in runs:
        print(f"{d}: cap ${cap:.2f}  python -m evals.run {' '.join(argv_)}")
    print(f"total cap ${total:.2f}, already spent ${used:.4f}")
    if args.dry_run:
        return 0
    for d, argv_, cap in runs:
        used = sum(spent(x) for x, _, _ in runs)
        if used + cap > total:
            print(f"stopping before {d}: ${used:.2f} spent + ${cap:.2f} cap > ${total:.2f} total", file=sys.stderr)
            break
        run.main(argv_)
    print(report.write_index(Path(cfg.get("runs_root", "runs"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
