import pytest

from dur_parse import format_duration, parse_duration


@pytest.mark.parametrize("text,expected", [
    ("1h30m", 5400.0), ("250ms", 0.25), ("1m250ms", 60.25), ("2h45m30s", 9930.0),
    ("1.5h", 5400.0), ("0.5s", 0.5), (".5s", 0.5), ("1500us", 0.0015), ("10ns", 1e-8),
    ("-2m", -120.0), ("+3s", 3.0), ("0", 0.0), ("1h1ms", 3600.001),
])
def test_parse(text, expected):
    assert parse_duration(text) == pytest.approx(expected, rel=1e-12, abs=1e-15)


@pytest.mark.parametrize("bad", ["", "  ", "5", "1x", "h", "1h 30m", "1hh", "--1s", "1.2.3s", "s1", "-", "1h-2m"])
def test_reject(bad):
    with pytest.raises(ValueError):
        parse_duration(bad)


def test_format_roundtrip():
    for n in [0, 59, 60, 3599, 3600, 86399]:
        assert parse_duration(format_duration(n)) == n
    assert format_duration(-90) == "-1m30s"
