"""Sliding-window JSONL log aggregator."""

from __future__ import annotations

import json
from typing import Any


class WindowAggregator:
    """Buggy baseline aggregator."""

    def __init__(self, window_sec: int = 60) -> None:
        self.window_sec = window_sec
        self.watermark: int | None = None
        self.malformed_lines: int = 0
        self._events: list[tuple[int, str, int]] = []

    def ingest_line(self, line: str) -> None:
        # BUG: crashes on blank/malformed lines, never evicts old events, ignores late events
        rec = json.loads(line)
        ts = int(rec["ts"])
        service = str(rec["service"])
        status = int(rec["status"])
        self.watermark = ts if self.watermark is None else max(self.watermark, ts)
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
            if rate > threshold:  # BUG: strict > instead of >=
                alerts.append(svc)

        return {
            "watermark": self.watermark,
            "malformed_lines": self.malformed_lines,
            "services": services,
            "alerts": sorted(alerts),
        }
