import random

import pytest

from retry_kit import RetryError, backoff_delays, retry


def test_delays_count_and_growth():
    assert backoff_delays(1) == []
    assert backoff_delays(4, base=0.5, factor=2.0) == [0.5, 1.0, 2.0]


def test_cap_applies_to_each_delay():
    assert backoff_delays(6, base=1.0, factor=3.0, max_delay=10.0) == [1.0, 3.0, 9.0, 10.0, 10.0]
    big = backoff_delays(200, base=1.0, factor=10.0, max_delay=5.0)
    assert len(big) == 199 and max(big) == 5.0


def test_full_jitter_within_capped_bound_and_seeded():
    d1 = backoff_delays(6, base=1.0, max_delay=4.0, jitter=True, rng=random.Random(7))
    d2 = backoff_delays(6, base=1.0, max_delay=4.0, jitter=True, rng=random.Random(7))
    assert d1 == d2
    for d, bound in zip(d1, [1.0, 2.0, 4.0, 4.0, 4.0]):
        assert 0.0 <= d <= bound


def test_retries_then_succeeds_and_sleeps_between_only():
    calls, slept = [], []
    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("x")
        return "ok"
    assert retry(flaky, max_attempts=5, base=1.0, sleep=slept.append) == "ok"
    assert len(calls) == 3 and slept == [1.0, 2.0]


def test_gives_up_without_trailing_sleep():
    slept = []
    def always():
        raise TimeoutError("t")
    with pytest.raises(RetryError) as ei:
        retry(always, max_attempts=3, base=1.0, sleep=slept.append)
    assert ei.value.attempts == 3 and isinstance(ei.value.last, TimeoutError)
    assert slept == [1.0, 2.0]


def test_non_retryable_errors_propagate_immediately():
    slept, calls = [], []
    def bad():
        calls.append(1)
        raise ValueError("bad input")
    with pytest.raises(ValueError):
        retry(bad, max_attempts=4, retry_on=(ConnectionError, TimeoutError), sleep=slept.append)
    assert calls == [1] and slept == []


def test_invalid_attempts():
    with pytest.raises(ValueError):
        retry(lambda: 1, max_attempts=0)
