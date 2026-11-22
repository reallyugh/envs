"""Exponential backoff with optional full jitter, and a retry helper."""

from __future__ import annotations

import random
import time
from typing import Callable, TypeVar

T = TypeVar("T")


class RetryError(Exception):
    def __init__(self, attempts: int, last: BaseException):
        super().__init__(f"gave up after {attempts} attempts: {last!r}")
        self.attempts, self.last = attempts, last


def backoff_delays(max_attempts: int, base: float = 0.1, factor: float = 2.0, max_delay: float = 30.0,
                   jitter: bool = False, rng: random.Random | None = None) -> list[float]:
    """Delays to sleep between attempts (there are max_attempts - 1 of them)."""
    rng = rng or random.Random()
    out = []
    for i in range(max_attempts):
        d = min(base, max_delay) * factor ** i
        if jitter:
            d = rng.uniform(0, d)
        out.append(d)
    return out


def retry(fn: Callable[[], T], *, max_attempts: int = 3, retry_on: tuple[type[BaseException], ...] = (Exception,),
          base: float = 0.1, factor: float = 2.0, max_delay: float = 30.0, jitter: bool = False,
          sleep: Callable[[float], None] = time.sleep, rng: random.Random | None = None) -> T:
    delays = backoff_delays(max_attempts, base, factor, max_delay, jitter, rng)
    last: BaseException | None = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            last = e
            sleep(delays[attempt])
    raise RetryError(max_attempts, last)
