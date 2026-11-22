#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/app}"
cat <<'EOF' > "${APP_DIR}/log_window/aggregator.py"
"""Sliding-window JSONL log aggregator."""

from __future__ import annotations

import json
from typing import Any


class WindowAggregator:
    """Sliding-window aggregator with watermark eviction and malformed-line accounting."""

    def __init__(self, window_sec: int = 60) -> None:
        if window_sec <= 0:
            raise ValueError("window_sec must be positive")
        self.window_sec = window_sec
        self.watermark: int | None = None
        self.malformed_lines: int = 0
        self._events: list[tuple[int, str, int]] = []

    def ingest_line(self, line: str) -> None:
        stripped = line.strip()
        if not stripped:
            return
        try:
            rec = json.loads(stripped)
        except json.JSONDecodeError:
            self.malformed_lines += 1
            return
        if not isinstance(rec, dict):
            self.malformed_lines += 1
            return

        ts = rec.get("ts")
        service = rec.get("service")
        status = rec.get("status")
        if (
            isinstance(ts, bool)
            or not isinstance(ts, int)
            or not isinstance(service, str)
            or not service
            or isinstance(status, bool)
            or not isinstance(status, int)
        ):
            self.malformed_lines += 1
            return

        if self.watermark is None or ts > self.watermark:
            self.watermark = ts
            cutoff = self.watermark - self.window_sec
            self._events = [ev for ev in self._events if ev[0] > cutoff]
            self._events.append((ts, service, status))
        else:
            cutoff = self.watermark - self.window_sec
            if ts > cutoff:
                self._events.append((ts, service, status))

    def summary(self, threshold: float = 0.25) -> dict[str, Any]:
        counts: dict[str, dict[str, int]] = {}
        for _ts, service, status in self._events:
            bucket = counts.setdefault(service, {"total": 0, "errors": 0})
            bucket["total"] += 1
            if status >= 500:
                bucket["errors"] += 1

        services: dict[str, dict[str, Any]] = {}
        alerts: list[str] = []
        for svc, data in sorted(counts.items()):
            rate = data["errors"] / data["total"] if data["total"] else 0.0
            services[svc] = {
                "total": data["total"],
                "errors": data["errors"],
                "error_rate": round(rate, 6),
            }
            if rate >= threshold:
                alerts.append(svc)

        return {
            "watermark": self.watermark,
            "malformed_lines": self.malformed_lines,
            "services": services,
            "alerts": sorted(alerts),
        }
EOF

cat <<'EOF' > "${APP_DIR}/log_window/cli.py"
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
    return 2 if result["alerts"] else 0


if __name__ == "__main__":
    sys.exit(main())
EOF
