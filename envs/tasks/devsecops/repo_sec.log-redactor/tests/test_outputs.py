import pytest

from redact import redact

SHA1 = "3f786850e387550fdab836ed7e6dc881de23001b"
SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
UUID = "123e4567-e89b-12d3-a456-426614174000"
GHP = "ghp_" + "aB3" * 12


@pytest.mark.parametrize("line,expected", [
    ("key=AKIAABCDEFGHIJKLMNOP done", "key=[REDACTED:aws_key] done"),
    ("short AKIAABCDEFGHIJKL", "short AKIAABCDEFGHIJKL"),
    ("auth: bearer abc.def-ghi", "auth: Bearer [REDACTED:bearer]"),
    ("Authorization: BEARER   xyz end", "Authorization: Bearer [REDACTED:bearer] end"),
    ("push with " + GHP + " ok", "push with [REDACTED:github_token] ok"),
    ("/login?user=bob&password=hunter2&next=/", "/login?user=bob&password=[REDACTED]&next=/"),
    ("Password: s3cr3t rest", "Password=[REDACTED] rest"),
    ("PWD = abc", "PWD=[REDACTED]"),
    ("passwd=x secret=y token=z", "passwd=[REDACTED] secret=[REDACTED] token=[REDACTED]"),
    ("tokenizer=bert my_token=x token_count=3", "tokenizer=bert my_token=x token_count=3"),
    ("commit " + SHA1 + " digest " + SHA256, "commit " + SHA1 + " digest " + SHA256),
    ("request " + UUID, "request " + UUID),
])
def test_redact(line, expected):
    assert redact(line) == expected


@pytest.mark.parametrize("line", [
    "password=[REDACTED] Bearer [REDACTED:bearer] [REDACTED:aws_key]",
    "x token: abc&pwd=q Bearer t " + GHP,
    "AKIAABCDEFGHIJKLMNOP " + SHA256,
])
def test_idempotent(line):
    once = redact(line)
    assert redact(once) == once
