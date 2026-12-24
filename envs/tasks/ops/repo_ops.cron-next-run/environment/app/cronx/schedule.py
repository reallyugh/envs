"""Compute upcoming fire times for cron expressions."""

from datetime import timedelta
from zoneinfo import ZoneInfo

RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 6)]


def _field(text, lo, hi):
    values = set()
    for item in text.split(","):
        step = 1
        if "/" in item:
            item, step = item.split("/")
            step = int(step)
        if item == "*":
            a, b = lo, hi
        elif "-" in item:
            a, b = map(int, item.split("-"))
        else:
            a = b = int(item)
        values.update(range(a, b + 1, step))
    return values


def next_runs(expr, after, n, tz):
    fields = expr.split()
    minutes, hours, doms, months, dows = (
        _field(f, lo, hi) for f, (lo, hi) in zip(fields, RANGES))
    zone = ZoneInfo(tz)
    t = after.astimezone(zone).replace(second=0, microsecond=0)
    horizon = t + timedelta(days=366)
    out = []
    while len(out) < n and t < horizon:
        if (t.minute in minutes and t.hour in hours and t.day in doms
                and t.month in months and t.isoweekday() % 7 in dows):
            out.append(t)
        t += timedelta(minutes=1)
    return out
