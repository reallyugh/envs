"""CLI entrypoint for log_window."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .aggregator import WindowAggregator


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sliding-window JSONL log aggregator")
    parser.add_argument("--window", type=int, default=60)
    parser.add_argument("--threshold", type=float, default=0.25)
    parser.add_argument("path", type=Path)
    args = parser.parse_args(argv)

    agg = WindowAggregator(window_sec=args.window)
    for line in args.path.read_text(encoding="utf-8").splitlines():
        agg.ingest_line(line)

    result = agg.summary(threshold=args.threshold)
    print(json.dumps(result, sort_keys=True))
    # BUG: always returns 0 even when alerts are triggered
    return 0


if __name__ == "__main__":
    sys.exit(main())
