from claimguard import is_valid, validate

NOW = 1_800_000_000


def test_fresh_token_is_valid():
    claims = {"exp": NOW + 3600, "iss": "https://issuer.test", "aud": "api"}
    assert validate(claims, now=NOW, issuer="https://issuer.test", audience="api") == []
    assert is_valid(claims, now=NOW)
