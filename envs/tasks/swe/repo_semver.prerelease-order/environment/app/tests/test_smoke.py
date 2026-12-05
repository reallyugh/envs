from semver_cmp import compare, parse


def test_parse_basic():
    assert str(parse("1.2.3")) == "1.2.3"
    assert compare("1.2.3", "1.10.0") == -1
