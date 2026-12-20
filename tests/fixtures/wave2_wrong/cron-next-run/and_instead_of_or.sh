#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/cronx/schedule.py")"
cat > "$APP_DIR/cronx/schedule.py" <<'PYEOF'
"""Compute upcoming fire times for cron expressions."""

import calendar
from datetime import MAXYEAR, date, datetime, timezone
from zoneinfo import ZoneInfo

RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]
MAX_DAYS = {1: 31, 2: 29, 3: 31, 4: 30, 5: 31, 6: 30, 7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31}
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


def _can_match(doms, months, dom_r, dow_r):
    # With day-of-week restricted (OR rule) or day-of-month unrestricted, every
    # month has a matching day. Otherwise some listed day must fit some listed
    # month in at least one year (Feb 29 exists in leap years).
    if dow_r or not dom_r:
        return True
    return any(d <= MAX_DAYS[m] for m in months for d in doms)


def _days(year, month, first, doms, dows, dom_r, dow_r):
    for d in range(first, calendar.monthrange(year, month)[1] + 1):
        dom_ok = d in doms
        dow_ok = (date(year, month, d).isoweekday() % 7) in dows
        if (dom_ok and dow_ok) if (dom_r and dow_r) else (dom_ok and dow_ok):
            yield d


def next_runs(expr, after, n, tz):
    minutes, hours, doms, months, dows, dom_r, dow_r = _parse(expr)
    if not _can_match(doms, months, dom_r, dow_r):
        raise ValueError(f"schedule {expr!r} can never fire")
    zone = ZoneInfo(tz)
    after_utc = after.astimezone(timezone.utc)
    start = after.astimezone(zone).date()
    hours, minutes, months = sorted(hours), sorted(minutes), sorted(months)
    out = []
    if n <= 0:
        return out
    year, last_hit = start.year, max(start.year, 2037)
    while year <= MAXYEAR:
        for mo in months:
            if (year, mo) < (start.year, start.month):
                continue
            first = start.day if (year, mo) == (start.year, start.month) else 1
            for d in _days(year, mo, first, doms, dows, dom_r, dow_r):
                for h in hours:
                    for m in minutes:
                        naive = datetime(year, mo, d, h, m)
                        try:
                            if not _exists(naive, zone):
                                continue
                            aware = naive.replace(tzinfo=zone, fold=0)
                            if aware.astimezone(timezone.utc) <= after_utc:
                                continue
                        except OverflowError:  # past the last representable datetime
                            raise ValueError(f"fewer than {n} fire times fit before year {MAXYEAR}")
                        out.append(aware)
                        last_hit = max(last_hit, year)
                        if len(out) >= n:
                            return out
        # Calendar and DST rules repeat within 400 years past the zone's
        # explicit transitions; nothing in that span means it never fires.
        if year - last_hit > 400:
            raise ValueError(f"schedule {expr!r} never fires in {tz}")
        year += 1
    # datetime range exhausted before n fire times were found
    raise ValueError(f"fewer than {n} fire times fit before year {MAXYEAR}")
PYEOF
