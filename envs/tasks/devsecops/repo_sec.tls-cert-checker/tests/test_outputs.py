from datetime import datetime, timedelta, timezone

from certlint import check_cert, hostname_matches

UTC = timezone.utc
CERT = {
    "subject_cn": "legacy.example.net",
    "san": ["DNS:www.example.com", "DNS:*.api.example.com", "IP:192.0.2.10"],
    "not_before": "2026-01-01T00:00:00Z",
    "not_after": "2026-12-31T23:59:59Z",
}
MID = datetime(2026, 6, 1, tzinfo=UTC)


def test_case_and_trailing_dot():
    assert hostname_matches(CERT, "WWW.Example.com.")
    assert hostname_matches(CERT, "www.example.com")
    assert not hostname_matches(CERT, "www.example.com..")


def test_cn_ignored_when_dns_sans_present():
    assert not hostname_matches(CERT, "legacy.example.net")
    only_ip = {"subject_cn": "Legacy.Example.net", "san": ["IP:192.0.2.10"]}
    assert hostname_matches(only_ip, "legacy.example.net")
    no_san = {"subject_cn": "legacy.example.net"}
    assert hostname_matches(no_san, "LEGACY.example.net.")


def test_wildcard_matches_exactly_one_label():
    assert hostname_matches(CERT, "v1.api.example.com")
    assert not hostname_matches(CERT, "api.example.com")
    assert not hostname_matches(CERT, "a.b.api.example.com")
    assert not hostname_matches(CERT, ".api.example.com")


def test_partial_and_inner_wildcards_never_match():
    cert = {"san": ["DNS:f*.example.com", "DNS:www.*.example.com", "DNS:*.com", "DNS:*"]}
    for host in ("foo.example.com", "f.example.com", "www.x.example.com", "example.com", "localhost"):
        assert not hostname_matches(cert, host), host


def test_ip_addresses_only_match_ip_entries():
    assert hostname_matches(CERT, "192.0.2.10")
    assert not hostname_matches(CERT, "192.0.2.11")
    sneaky = {"subject_cn": "192.0.2.10", "san": ["DNS:192.0.2.10", "DNS:*.0.2.10"]}
    assert not hostname_matches(sneaky, "192.0.2.10")
    assert not hostname_matches({"san": ["IP:192.0.2.10"]}, "host.192.0.2.10")


def test_out_of_range_dotted_quad_is_a_dns_name():
    assert hostname_matches({"san": ["DNS:999.1.1.1"]}, "999.1.1.1")


def test_valid_and_mismatch():
    assert check_cert(CERT, "www.example.com", MID) == []
    assert check_cert(CERT, "other.example.org", MID) == ["hostname mismatch"]


def test_not_yet_valid_ordering():
    before = datetime(2025, 12, 31, 23, 59, 59, tzinfo=UTC)
    assert check_cert(CERT, "nope.example.org", before) == ["not yet valid", "hostname mismatch"]
    assert check_cert(CERT, "www.example.com", datetime(2026, 1, 1, tzinfo=UTC)) == []


def test_expiry_boundary_is_inclusive():
    end = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)
    assert check_cert(CERT, "www.example.com", end) == ["expires in 0 days"]
    assert check_cert(CERT, "www.example.com", end + timedelta(seconds=1)) == ["expired"]


def test_days_remaining_round_down():
    now = datetime(2026, 12, 21, 0, 0, 1, tzinfo=UTC)
    assert check_cert(CERT, "www.example.com", now) == ["expires in 10 days"]
    assert check_cert(CERT, "www.example.com", now, warn_days=5) == []


def test_warn_window_is_strict():
    end = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)
    assert check_cert(CERT, "www.example.com", end - timedelta(days=30)) == []
    assert check_cert(CERT, "www.example.com", end - timedelta(days=30) + timedelta(seconds=1)) == \
        ["expires in 29 days"]


def test_numeric_utc_offsets():
    cert = dict(CERT, not_before="2026-01-01T09:00:00+09:00", not_after="2026-12-31T18:59:59-05:00")
    assert check_cert(cert, "www.example.com", datetime(2026, 1, 1, tzinfo=UTC)) == []
    late = datetime(2026, 12, 31, 20, 0, 0, tzinfo=UTC)
    assert check_cert(cert, "www.example.com", late) == ["expires in 0 days"]
    assert check_cert(cert, "www.example.com", datetime(2027, 1, 1, tzinfo=UTC)) == ["expired"]
