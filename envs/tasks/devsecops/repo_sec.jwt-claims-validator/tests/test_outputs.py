from claimguard import is_valid, validate

NOW = 1_800_000_000
ISS = "https://issuer.test"


def test_valid_token():
    claims = {"exp": NOW + 60, "nbf": NOW - 5, "iat": NOW - 5, "iss": ISS, "aud": "api"}
    assert validate(claims, now=NOW, issuer=ISS, audience="api", max_age=300) == []


def test_missing_required_in_order():
    assert validate({}, now=NOW, required=("sub", "exp")) == ["missing:sub", "missing:exp"]
    assert validate({"sub": "u1"}, now=NOW, required=()) == []


def test_exp_boundary_and_leeway():
    assert validate({"exp": NOW}, now=NOW) == ["expired"]
    assert validate({"exp": NOW + 1}, now=NOW) == []
    assert validate({"exp": NOW - 30}, now=NOW, leeway=30) == ["expired"]
    assert validate({"exp": NOW - 29}, now=NOW, leeway=30) == []


def test_nbf_with_leeway():
    assert validate({"exp": NOW + 99, "nbf": NOW + 10}, now=NOW) == ["not_yet_valid"]
    assert validate({"exp": NOW + 99, "nbf": NOW + 10}, now=NOW, leeway=10) == []
    assert validate({"exp": NOW + 99, "nbf": NOW}, now=NOW) == []


def test_numbers_exclude_bools_and_strings():
    assert validate({"exp": True}, now=NOW) == ["invalid:exp"]
    assert validate({"exp": str(NOW + 100)}, now=NOW) == ["invalid:exp"]
    assert validate({"exp": NOW + 0.5, "nbf": False}, now=NOW) == ["invalid:nbf"]
    assert validate({"exp": NOW + 10, "iat": None}, now=NOW) == ["invalid:iat"]


def test_iat_in_future():
    assert validate({"exp": NOW + 99, "iat": NOW + 5}, now=NOW) == ["issued_in_future"]
    assert validate({"exp": NOW + 99, "iat": NOW + 5}, now=NOW, leeway=5) == []


def test_max_age_with_leeway():
    claims = {"exp": NOW + 99, "iat": NOW - 100}
    assert validate(claims, now=NOW, max_age=60) == ["too_old"]
    assert validate(claims, now=NOW, max_age=60, leeway=40) == []
    assert validate(claims, now=NOW, max_age=100) == []
    assert validate(claims, now=NOW) == []


def test_max_age_requires_iat_once():
    assert validate({"exp": NOW + 99}, now=NOW, max_age=60) == ["missing:iat"]
    assert validate({}, now=NOW, max_age=60, required=("exp", "iat")) == ["missing:exp", "missing:iat"]
    assert validate({"exp": NOW + 99, "iss": "x"}, now=NOW, max_age=60, issuer=ISS) == \
        ["missing:iat", "bad_issuer"]


def test_issuer_is_exact():
    base = {"exp": NOW + 99}
    assert validate(dict(base, iss="https://Issuer.test"), now=NOW, issuer=ISS) == ["bad_issuer"]
    assert validate(base, now=NOW, issuer=ISS) == ["bad_issuer"]
    assert validate(dict(base, iss="anything"), now=NOW) == []


def test_audience_string_or_list():
    base = {"exp": NOW + 99}
    assert validate(dict(base, aud=["web", "api"]), now=NOW, audience="api") == []
    assert validate(dict(base, aud=["web"]), now=NOW, audience="api") == ["bad_audience"]
    assert validate(dict(base, aud="API"), now=NOW, audience="api") == ["bad_audience"]
    assert validate(base, now=NOW, audience="api") == ["bad_audience"]
    assert validate(dict(base, aud="other"), now=NOW) == []


def test_error_order():
    claims = {"exp": NOW - 1, "nbf": NOW + 100, "iat": NOW + 100, "iss": "x", "aud": ["y"]}
    assert validate(claims, now=NOW, issuer=ISS, audience="api", required=("exp", "sub")) == [
        "missing:sub", "expired", "not_yet_valid", "issued_in_future", "bad_issuer", "bad_audience",
    ]


def test_is_valid():
    assert is_valid({"exp": NOW + 1, "aud": ["a", "b"]}, now=NOW, audience="b")
    assert not is_valid({"exp": NOW}, now=NOW)
