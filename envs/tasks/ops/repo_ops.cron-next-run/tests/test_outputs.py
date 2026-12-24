import signal
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from cronx import next_runs

NY = ZoneInfo("America/New_York")


@pytest.fixture(autouse=True)
def _time_limit():
    def boom(*_):
        raise TimeoutError("test exceeded 10s")
    old = signal.signal(signal.SIGALRM, boom)
    signal.alarm(10)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, old)


def wall(dts):
    return [(d.year, d.month, d.day, d.hour, d.minute) for d in dts]


def test_strictly_after_and_tz_conversion():
    after = datetime(2026, 1, 1, 14, 0, tzinfo=timezone.utc)  # 09:00 in New York
    out = next_runs("0 9 * * *", after, 2, "America/New_York")
    assert wall(out) == [(2026, 1, 2, 9, 0), (2026, 1, 3, 9, 0)]
    assert all(d.tzinfo is not None and d.utcoffset().total_seconds() == -5 * 3600 for d in out)


def test_dom_dow_or_rule():
    after = datetime(2026, 1, 1, 0, 0, tzinfo=NY)
    out = next_runs("0 0 13 * FRI", after, 4, "America/New_York")
    assert wall(out) == [(2026, 1, 2, 0, 0), (2026, 1, 9, 0, 0), (2026, 1, 13, 0, 0), (2026, 1, 16, 0, 0)]


def test_only_dow_restricted():
    after = datetime(2026, 1, 1, 0, 0, tzinfo=NY)
    a = next_runs("0 9 * * 7", after, 3, "America/New_York")
    b = next_runs("0 9 * * sun", after, 3, "America/New_York")
    c = next_runs("0 9 * * 0", after, 3, "America/New_York")
    assert wall(a) == wall(b) == wall(c) == [(2026, 1, 4, 9, 0), (2026, 1, 11, 9, 0), (2026, 1, 18, 9, 0)]


def test_ranges_steps_names():
    after = datetime(2026, 2, 27, 23, 0, tzinfo=timezone.utc)
    out = next_runs("0-30/15 */12 * jan-feb,Dec mon-fri", after, 4, "UTC")
    assert wall(out) == [(2026, 12, 1, 0, 0), (2026, 12, 1, 0, 15), (2026, 12, 1, 0, 30), (2026, 12, 1, 12, 0)]


def test_spring_forward_skips_missing_time():
    after = datetime(2026, 3, 7, 12, 0, tzinfo=NY)
    out = next_runs("30 2 * * *", after, 2, "America/New_York")
    assert wall(out) == [(2026, 3, 9, 2, 30), (2026, 3, 10, 2, 30)]


def test_fall_back_fires_once_first_occurrence():
    after = datetime(2026, 10, 31, 12, 0, tzinfo=NY)
    out = next_runs("30 1 * * *", after, 2, "America/New_York")
    assert wall(out) == [(2026, 11, 1, 1, 30), (2026, 11, 2, 1, 30)]
    assert out[0].astimezone(timezone.utc).hour == 5  # 01:30 EDT, the first occurrence
    hourly = next_runs("0 * * * *", datetime(2026, 11, 1, 4, 30, tzinfo=timezone.utc), 3, "America/New_York")
    assert [d.astimezone(timezone.utc).hour for d in hourly] == [5, 7, 8]


def test_leap_day_returns_all_n():
    out = next_runs("0 0 29 2 *", datetime(2026, 1, 1, tzinfo=timezone.utc), 10, "UTC")
    assert wall(out) == [(y, 2, 29, 0, 0) for y in range(2028, 2068, 4)]


def test_yearly_schedule_returns_all_n_beyond_30_years():
    out = next_runs("0 0 1 1 *", datetime(2026, 1, 1, tzinfo=timezone.utc), 31, "UTC")
    assert wall(out) == [(y, 1, 1, 0, 0) for y in range(2027, 2058)]


def test_datetime_exhaustion_raises_value_error():
    after = datetime(9990, 1, 1, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        next_runs("0 0 1 1 *", after, 20, "UTC")
    with pytest.raises(ValueError):
        next_runs("0 0 1 1 *", datetime(9999, 6, 1, tzinfo=timezone.utc), 1, "Pacific/Auckland")
    assert wall(next_runs("0 0 1 1 *", after, 3, "UTC")) == [(9991, 1, 1, 0, 0), (9992, 1, 1, 0, 0), (9993, 1, 1, 0, 0)]
    assert next_runs("0 0 1 1 *", after, 0, "UTC") == []


def test_sparse_but_possible_schedules():
    after = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert wall(next_runs("0 0 31 2,3 *", after, 2, "UTC")) == [(2026, 3, 31, 0, 0), (2027, 3, 31, 0, 0)]
    assert wall(next_runs("0 0 30 2 1", after, 2, "UTC")) == [(2026, 2, 2, 0, 0), (2026, 2, 9, 0, 0)]  # OR rule: Mondays in Feb


@pytest.mark.parametrize("expr", ["0 0 30 2 *", "0 0 31 2 *", "0 0 30,31 2 *", "0 0 31 4,6,9,11 *"])
def test_impossible_schedule_raises(expr):
    with pytest.raises(ValueError):
        next_runs(expr, datetime(2026, 1, 1, tzinfo=timezone.utc), 1, "UTC")


@pytest.mark.parametrize("expr", ["* * * *", "60 * * * *", "* 24 * * *", "* * 0 * *", "* * * 13 *", "* * * * 8", "*/0 * * * *", "* * * foo *"])
def test_invalid(expr):
    with pytest.raises(ValueError):
        next_runs(expr, datetime(2026, 1, 1, tzinfo=timezone.utc), 1, "UTC")
