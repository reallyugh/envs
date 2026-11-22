from dur_parse import format_duration, parse_duration


def test_simple():
    assert parse_duration("90s") == 90
    assert format_duration(5400) == "1h30m0s"
