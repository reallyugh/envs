from datetime import datetime
from zoneinfo import ZoneInfo

from cronx import next_runs


def test_every_hour():
    after = datetime(2026, 1, 5, 10, 30, tzinfo=ZoneInfo("UTC"))
    assert next_runs("0 * * * *", after, 1, "UTC")[0].hour == 11
