"""Readable reports for eval runs.

    python -m evals.report runs/              # RUN.md in every run dir + runs/INDEX.md
    python -m evals.report runs/qwen3-8b      # one run

Means are over scored attempts only (ok, turn_limit, timeout). Refused and truncated attempts
are counted on their own, and unresolved errors (no row yet for that task and rep) are listed,
so a run with many errors can't pass for a clean one.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from evals.run import EXCLUDED, SCORED, key, read_jsonl


def _mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 1) if xs else None


def _fmt(x) -> str:
    return "–" if x is None else (f"{x:.1f}" if isinstance(x, float) else str(x))


def load(run_dir: Path) -> tuple[dict, list[dict], list[dict]]:
    meta = json.loads((run_dir / "run.json").read_text()) if (run_dir / "run.json").exists() else {}
    rows = read_jsonl(run_dir / "rollouts.jsonl")
    done = {key(r["task"], r["rep"]) for r in rows}
    unresolved = [e for e in read_jsonl(run_dir / "errors.jsonl") if key(e["task"], e["rep"]) not in done]
    latest: dict[str, dict] = {}
    for e in unresolved:  # the latest error per (task, rep)
        latest[key(e["task"], e["rep"])] = e
    return meta, rows, list(latest.values())


def summarize(rows: list[dict], errors: list[dict]) -> dict:
    scored = [r for r in rows if r.get("status") in SCORED]

    def group(field: str) -> dict:
        out = {}
        for v in sorted({r.get(field) for r in scored if r.get(field)}):
            sub = [r for r in scored if r.get(field) == v]
            out[v] = {"n": len(sub), "mean": _mean([r["score"] for r in sub]),
                      "pass_rate": round(sum(1 for r in sub if r.get("passed")) / len(sub), 3)}
        return out

    return {
        "scored": len(scored),
        "mean": _mean([r["score"] for r in scored]),
        "pass_rate": round(sum(1 for r in scored if r.get("passed")) / len(scored), 3) if scored else None,
        "by_split": group("split"), "by_family": group("family"),
        "refused": sum(1 for r in rows if r.get("status") == "refused"),
        "truncated": sum(1 for r in rows if r.get("status") == "truncated"),
        "excluded": sum(1 for r in rows if r.get("status") in EXCLUDED),
        "errors": len(errors), "error_kinds": sorted({e.get("kind", "?") for e in errors}),
        "usd": round(sum(r.get("usd") or 0 for r in rows), 4),
    }


def label(meta: dict) -> str:
    if meta.get("policy") in ("oracle", "null"):
        return f"baseline: {meta['policy']}"
    return f"{meta.get('provider')}:{meta.get('model')}"


def write_run(run_dir: Path) -> Path:
    meta, rows, errors = load(run_dir)
    s = summarize(rows, errors)
    L = [f"# {run_dir.name}", "", f"**{label(meta)}**"
         + (f", effort `{meta['effort']}`" if meta.get("effort") else "")
         + (f", served as `{meta['served_model_pin']}`" if meta.get("served_model_pin") else ""), "",
         f"Split `{meta.get('split')}`, {meta.get('reps')} rep(s) per task, {len(meta.get('tasks', []))} tasks. "
         f"Estimated spend ${s['usd']:.4f}.", "",
         "| scored | mean score | pass rate | refused | truncated | unresolved errors |",
         "|---|---|---|---|---|---|",
         f"| {s['scored']} | {_fmt(s['mean'])} | {_fmt(s['pass_rate'])} | {s['refused']} | {s['truncated']} | "
         f"{s['errors']}{' (' + ', '.join(s['error_kinds']) + ')' if s['errors'] else ''} |", ""]
    for title, g in (("By split", s["by_split"]), ("By family", s["by_family"])):
        if g:
            L += [f"## {title}", "", "| | n | mean | pass rate |", "|---|---|---|---|"]
            L += [f"| {k} | {v['n']} | {_fmt(v['mean'])} | {v['pass_rate']} |" for k, v in g.items()]
            L.append("")
    L += ["## Attempts", "", "| task | split | rep | status | score | steps | $ | trace |", "|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: (r["task"], r["rep"])):
        fam, slug = r["task"].split("/", 1)
        trace = f"traces/{fam}__{slug}__rep{r['rep']}.json"
        L.append(f"| {r['task']} | {r.get('split') or '–'} | {r['rep']} | {r.get('status')} | {_fmt(r.get('score'))} | "
                 f"{r.get('steps', '–')} | {r.get('usd', 0):.4f} | [json]({trace}) |")
    if errors:
        L += ["", "## Unresolved errors (retried on the next run)", "", "| task | rep | kind | error |", "|---|---|---|---|"]
        L += [f"| {e['task']} | {e['rep']} | {e.get('kind')} | {str(e.get('error', ''))[:160].replace('|', '/')} |" for e in errors]
    path = run_dir / "RUN.md"
    path.write_text("\n".join(L) + "\n")
    return path


def write_index(root: Path) -> Path:
    runs = []
    for d in sorted(p.parent for p in root.glob("*/run.json")):
        if not (d / "rollouts.jsonl").exists():
            # Without its rows a run would be rewritten as an empty report; leave it alone.
            print(f"warning: {d} has run.json but no rollouts.jsonl; skipping it", file=sys.stderr)
            continue
        runs.append(d)
    fams: list[str] = []
    data = []
    for d in runs:
        write_run(d)
        meta, rows, errors = load(d)
        s = summarize(rows, errors)
        data.append((d, meta, s))
        fams += [f for f in s["by_family"] if f not in fams]
    fams.sort()
    head = ["run", "policy / model", "effort", "scored", "errors", "mean", "test mean", "dev mean"] + fams
    L = [f"# Eval runs", "", "Means are over scored attempts (0–100). Test is held out; dev is what prompts were tuned on.", "",
         "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for d, meta, s in data:
        cells = [f"[{d.name}]({d.name}/RUN.md)", label(meta), meta.get("effort") or "–", str(s["scored"]), str(s["errors"]),
                 _fmt(s["mean"]), _fmt(s["by_split"].get("test", {}).get("mean")), _fmt(s["by_split"].get("dev", {}).get("mean"))]
        cells += [_fmt(s["by_family"].get(f, {}).get("mean")) for f in fams]
        L.append("| " + " | ".join(cells) + " |")
    path = root / "INDEX.md"
    path.write_text("\n".join(L) + "\n")
    return path


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    p = Path(args[0])
    if (p / "run.json").exists() and not (p / "rollouts.jsonl").exists():
        print(f"{p} has no rollouts.jsonl; refusing to overwrite its RUN.md", file=sys.stderr)
        return 1
    print(write_run(p) if (p / "run.json").exists() else write_index(p))
    return 0


if __name__ == "__main__":
    sys.exit(main())
