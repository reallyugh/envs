#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/cronx/schedule.py")"
cat > "$APP_DIR/cronx/schedule.py" <<'PYEOF'
"""Compute upcoming fire times for cron expressions."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]
MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}
DAYS = {d: i for i, d in enumerate(["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"])}


def _num(tok, names):
    t = tok.upper()
    if names and t in names:
        return names[t]
    if not t.isdigit():
        raise ValueError(f"bad value {tok!r}")
    return int(t)


def _field(text, lo, hi, names=None):
    values = set()
    if not text:
        raise ValueError("empty field")
    for item in text.split(","):
        step = 1
        if "/" in item:
            item, s = item.split("/", 1)
            if not s.isdigit() or int(s) < 1:
                raise ValueError(f"bad step {s!r}")
            step = int(s)
        if item == "*":
            a, b = lo, hi
        elif "-" in item:
            x, y = item.split("-", 1)
            a, b = _num(x, names), _num(y, names)
        else:
            a = _num(item, names)
            b = hi if step != 1 else a
        if not (lo <= a <= hi and lo <= b <= hi) or a > b:
            raise ValueError(f"out of range {item!r}")
        values.update(range(a, b + 1, step))
    return values


def _parse(expr):
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError("cron expression needs 5 fields")
    minutes = _field(fields[0], 0, 59)
    hours = _field(fields[1], 0, 23)
    doms = _field(fields[2], 1, 31)
    months = _field(fields[3], 1, 12, MONTHS)
    dows = {d % 7 for d in _field(fields[4], 0, 7, DAYS)}
    return minutes, hours, doms, months, dows, fields[2] != "*", fields[4] != "*"


def _exists(naive, zone):
    aware = naive.replace(tzinfo=zone, fold=0)
    back = aware.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None)
    return back == naive


def next_runs(expr, after, n, tz):
    minutes, hours, doms, months, dows, dom_r, dow_r = _parse(expr)
    zone = ZoneInfo(tz)
    after_utc = after.astimezone(timezone.utc)
    day = after.astimezone(zone).date() - timedelta(days=1)
    out = []
    for _ in range(366 * 30):
        if len(out) >= n:
            break
        day += timedelta(days=1)
        if day.month not in months:
            continue
        dom_ok = day.day in doms
        dow_ok = (day.isoweekday() % 7) in dows
        if dom_r and dow_r:
            ok = dom_ok or dow_ok
        else:
            ok = dom_ok and dow_ok
        if not ok:
            continue
        for h in sorted(hours):
            for m in sorted(minutes):
                naive = datetime(day.year, day.month, day.day, h, m)
                if not _exists(naive, zone):
                    continue
                aware = naive.replace(tzinfo=zone, fold=0)
                if aware.astimezone(timezone.utc) <= after_utc:
                    continue
                out.append(aware)
                if len(out) >= n:
                    break
            if len(out) >= n:
                break
    return out
PYEOF
