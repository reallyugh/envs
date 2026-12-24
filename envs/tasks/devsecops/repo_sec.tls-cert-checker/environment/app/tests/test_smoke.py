from datetime import datetime, timezone

from certlint import check_cert, hostname_matches

CERT = {"san": ["DNS:www.example.com"], "not_before": "2026-01-01T00:00:00Z", "not_after": "2027-01-01T00:00:00Z"}


def test_exact_name():
    assert hostname_matches(CERT, "www.example.com")
    assert not hostname_matches(CERT, "mail.example.com")


def test_valid_cert_has_no_problems():
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert check_cert(CERT, "www.example.com", now) == []
