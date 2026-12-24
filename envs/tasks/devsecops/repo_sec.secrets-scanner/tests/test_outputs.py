import pytest

from keyscan import scan, shannon_entropy

HI32 = "Zx8Qp2Lm9Rt4Vw7Ky1Nc5Hb3Jd6Fg0Ts"  # 32 distinct chars: exactly 5.0 bits


def test_entropy_in_bits():
    assert shannon_entropy("") == 0.0
    assert shannon_entropy("aaaa") == 0.0
    assert shannon_entropy("abab") == pytest.approx(1.0)
    assert shannon_entropy("0123456789abcdef") == pytest.approx(4.0)
    assert shannon_entropy("aab") == pytest.approx(0.9182958, abs=1e-6)
    assert shannon_entropy(HI32) == pytest.approx(5.0)


def test_assignment_forms_and_columns():
    text = ('DB_PASSWORD=hunter2\n'
            'export API_TOKEN=abc123\n'
            '  db_password: "s3cr3t value"\n'
            'client.apikey =  k-1\n')
    assert scan(text) == [(1, 13, "KS002"), (2, 18, "KS002"), (3, 17, "KS002"), (4, 18, "KS002")]


def test_inline_comments_and_quoted_hash():
    text = ("SECRET_KEY=abc # rotate monthly\n"
            'TOKEN="abc # not a comment"\n'
            "BUILD_SEED=" + HI32 + "  # generated\n")
    assert scan(text) == [(1, 12, "KS002"), (2, 8, "KS002"), (3, 12, "KS003")]


def test_placeholders_and_empty_values():
    text = "DB_PASSWORD=${DB_PASSWORD}\napi_key: <your-key-here>\nTOKEN=\nPASSWORD=''\n"
    assert scan(text) == []


def test_entropy_threshold_and_minimum_length():
    twenty = "abcdefghijklmnopqrst"
    sha = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    text = "A=%s\nB=%s\nC=%s\nD=%s\n" % (twenty, twenty[:19], "0123456789abcdef" * 2, sha)
    assert scan(text) == [(1, 3, "KS003"), (3, 3, "KS003")]


def test_min_entropy_parameter():
    assert scan("X=%s\n" % HI32, min_entropy=5.5) == []
    assert scan("X=%s\n" % HI32, min_entropy=5.0) == [(1, 3, "KS003")]


def test_private_key_markers():
    text = ("-----BEGIN PRIVATE KEY-----\nMIIB\n-----END PRIVATE KEY-----\n"
            "ssh_key: -----BEGIN OPENSSH PRIVATE KEY-----\n-----BEGIN PUBLIC KEY-----\n")
    assert scan(text) == [(1, 1, "KS001"), (4, 10, "KS001")]


def test_same_line_allowlist():
    text = ("API_TOKEN=abc123 #keyscan:allow test fixture\n"
            "API_TOKEN=abc123  # keyscan:allow\n"
            "API_TOKEN=abc123\n")
    assert scan(text) == [(3, 11, "KS002")]


def test_allow_next_line():
    text = "# keyscan:allow-next (rotated, kept for docs)\nDB_PASSWORD=old\nDB_PASSWORD=new\n"
    assert scan(text) == [(3, 13, "KS002")]


def test_allow_next_applies_to_the_very_next_line_only():
    assert scan("  #keyscan:allow-next\n\nTOKEN=x\n") == [(3, 7, "KS002")]


def test_comment_lines_are_skipped():
    assert scan("# PASSWORD=foo\n    # token: bar\n") == []


def test_one_finding_per_line_secret_wins():
    assert scan("password_token=%s\n" % HI32) == [(1, 16, "KS002")]


def test_yaml_nested_high_entropy():
    text = "app:\n  signing.key-material: '%s'\n  name: demo\n" % HI32
    assert scan(text) == [(2, 26, "KS003")]
