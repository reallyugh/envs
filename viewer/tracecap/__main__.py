"""CLI: python -m viewer.tracecap run --traces DIR_OR_FILE ... --out viewer/out

Examples
--------
# Two traces per (category, source, outcome) bucket, PNGs + mp4/webm, 4 parallel browsers
python -m viewer.tracecap run --traces runs/traces --per-cell 2 --workers 4

# Only failing k8s and docker rollouts, viewer pages only (no capture)
python -m viewer.tracecap run --traces runs/traces --category k8s --category docker \
    --source rollout --outcome fail --no-capture

# Just show what the sampler would pick
python -m viewer.tracecap sample --traces runs/traces --per-cell 1
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
from pathlib import Path

from . import sampler
from .adapter import load_traces
from .capture import STATIC, _embed_json, capture_all, write_viewer

DEFAULT_OUT = Path(__file__).resolve().parent.parent / "out"


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--traces", nargs="+", required=True, help="trace files (.json/.jsonl) or directories")
    p.add_argument("--per-cell", type=int, default=2, help="traces per (category, source, outcome) bucket")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--max", type=int, default=None, dest="max_total", help="cap on total traces")
    p.add_argument("--category", action="append", help="keep only these categories (repeatable)")
    p.add_argument("--source", action="append", choices=["teacher", "rollout", "hand_written", "unknown"])
    p.add_argument("--outcome", action="append", choices=["pass", "fail", "unscored"])
    p.add_argument("--pair-by-task", action="store_true", help="prefer tasks that have both teacher and rollout traces")
    p.add_argument("--all", action="store_true", help="skip sampling and take every trace")


def _select(args):
    traces = load_traces(args.traces)
    if args.all:
        return traces, traces
    picked = sampler.sample(
        traces,
        per_cell=args.per_cell,
        seed=args.seed,
        categories=args.category,
        sources=args.source,
        outcomes=args.outcome,
        max_total=args.max_total,
        pair_by_task=args.pair_by_task,
    )
    return traces, picked


def write_gallery(out: Path, picked, results_by_id, renderer: str, note: str) -> Path:
    items = []
    for t in picked:
        tdir = out / t.id
        files = set(results_by_id.get(t.id, []))
        items.append(
            {
                "id": t.id,
                "dir": t.id,
                "task": str(t.meta.get("task") or t.id),
                "category": t.category,
                "source": t.source,
                "outcome": t.outcome,
                "reward": t.meta.get("reward"),
                "model": t.meta.get("model"),
                "example": bool(t.meta.get("example")),
                "steps": len(t.steps),
                "frames": len(list((tdir / "frames").glob("*.png"))) if (tdir / "frames").exists() else 0,
                "has": {
                    "thumb": (tdir / "thumb.png").exists(),
                    "mp4": "video.mp4" in files or (tdir / "video.mp4").exists(),
                    "webm": "video.webm" in files or (tdir / "video.webm").exists(),
                    "contact": (tdir / "contact.png").exists(),
                },
            }
        )
    data = {
        "items": items,
        "renderer": renderer,
        "renderer_note": note,
        "built": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    (out / "manifest.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    html = (STATIC / "gallery.html").read_text(encoding="utf-8").replace("__GALLERY_JSON__", _embed_json(data))
    p = out / "index.html"
    p.write_text(html, encoding="utf-8")
    return p


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m viewer.tracecap", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("sample", help="print the subset the sampler would pick")
    _add_common(sp)

    rp = sub.add_parser("run", help="sample, write viewer pages, capture PNGs + video, build the gallery")
    _add_common(rp)
    rp.add_argument("--out", type=Path, default=DEFAULT_OUT)
    rp.add_argument("--renderer", choices=["auto", "playwright", "pil"], default="auto")
    rp.add_argument("--video", choices=["frames", "recorded"], default="frames",
                    help="frames: encode the PNG stream with per-step hold times (fast, exact); "
                         "recorded: Playwright's own screen recording in real time")
    rp.add_argument("--no-webm", action="store_true", help="mp4 only (faster)")
    rp.add_argument("--workers", type=int, default=1, help="parallel capture processes")
    rp.add_argument("--no-capture", action="store_true", help="only write viewer pages and the gallery")

    args = ap.parse_args(argv)
    all_traces, picked = _select(args)
    print(f"loaded {len(all_traces)} traces; picked {len(picked)}", file=sys.stderr)
    for k, v in sampler.summary(picked).items():
        print(f"  {k}: {v}", file=sys.stderr)

    if args.cmd == "sample":
        for t in picked:
            print(f"{t.id}\t{t.category}\t{t.source}\t{t.outcome}\t{t.source_path}")
        return 0

    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    results_by_id: dict[str, list[str]] = {}
    renderer, note = "none", "pages only"
    if args.no_capture:
        for t in picked:
            write_viewer(t, out / t.id)
    else:
        renderer, note, results = capture_all(
            picked, out, renderer=args.renderer, video_mode=args.video, workers=args.workers, webm=not args.no_webm
        )
        if note:
            print(f"renderer: pil ({note})", file=sys.stderr)
        for r in results:
            results_by_id[r.trace_id] = r.files
            print(f"  {r.trace_id}: {r.frames} frames, {', '.join(r.files) or 'no video'} {r.note}".rstrip(), file=sys.stderr)
    g = write_gallery(out, picked, results_by_id, renderer, note)
    print(f"gallery: {g}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
