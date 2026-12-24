import pytest

from verspec import compare, matches, parse_version, sort_versions

CHAIN = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2",
         "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0"]


def test_compare_release_parts_and_build():
    assert compare("1.2.3", "1.2.10") == -1
    assert compare("2.0.0", "1.99.99") == 1
    assert compare("v1.0.0", "1.0.0") == 0
    assert compare("1.0.0+a", "1.0.0+b") == 0


def test_prerelease_precedence_chain():
    for lo, hi in zip(CHAIN, CHAIN[1:]):
        assert compare(lo, hi) == -1, (lo, hi)
        assert compare(hi, lo) == 1, (hi, lo)


def test_numeric_identifiers_lower_than_alphanumeric():
    assert compare("1.0.0-2", "1.0.0-a") == -1
    assert compare("1.0.0-rc.10", "1.0.0-rc.9") == 1


@pytest.mark.parametrize("bad", ["1.2", "1.2.x", "1.2.3-", "1.2.3.4", "", "1.2.3-a..b", "1.2.3+"])
def test_invalid_versions(bad):
    with pytest.raises(ValueError):
        parse_version(bad)


def test_sort_versions_is_stable_by_precedence():
    shuffled = ["1.0.0", "1.0.0-beta.11", "1.0.0-alpha", "1.0.0-rc.1", "1.0.0-beta.2",
                "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-alpha.1"]
    assert sort_versions(shuffled) == CHAIN
    assert sort_versions(["1.0.0+b", "0.9.0", "1.0.0", "1.0.0+a"]) == ["0.9.0", "1.0.0+b", "1.0.0", "1.0.0+a"]


def test_simple_comparators():
    assert matches("1.2.0", "1.2.0")
    assert matches("1.2.0", "=1.2.0")
    assert matches("1.2.0", "<=1.2.0")
    assert not matches("1.2.0", ">1.2.0")
    assert not matches("1.1.9", ">=1.2.0 <1.5.0")
    assert matches("1.2.3+build.7", "=1.2.3")
    assert matches("v1.4.0", ">=v1.0.0 <2.0.0")


def test_or_without_spaces():
    spec = ">=1.0.0 <1.2.0||>=2.0.0 <2.4.0"
    assert matches("2.3.0", spec)
    assert matches("1.1.0", spec)
    assert not matches("1.3.0", spec)


def test_whitespace_between_operator_and_version():
    assert matches("1.2.5", ">= 1.2.0 < 1.3.0")
    assert not matches("1.3.0", ">= 1.2.0 < 1.3.0")
    assert matches("0.9.0", "<  1.0.0 ||  >=  3.0.0")


def test_prerelease_excluded_without_matching_tuple():
    assert not matches("1.3.0-beta.2", ">=1.2.0 <1.4.0")
    assert matches("1.3.0-beta.2", ">=1.3.0-beta.1 <1.3.0")
    assert not matches("1.3.0-alpha", ">=1.3.0-beta.1 <1.3.0")
    assert not matches("2.0.0-rc.1", "<2.0.0")


def test_prerelease_rule_is_per_set():
    assert matches("1.3.0-beta.2", ">=1.3.0-alpha <1.3.0 || >=2.0.0")
    assert not matches("2.0.0-rc.1", ">=1.3.0-alpha <1.4.0 || >=1.0.0")


def test_include_prerelease_uses_plain_precedence():
    assert matches("1.3.0-beta.2", ">=1.2.0 <1.4.0", include_prerelease=True)
    assert matches("2.0.0-rc.1", "<2.0.0", include_prerelease=True)


def test_star_set():
    assert matches("0.0.1", "*")
    assert not matches("1.0.0-rc.1", "*")
    assert matches("1.0.0-rc.1", "*", include_prerelease=True)
    assert matches("5.0.0", "<1.0.0 || *")


def test_numeric_prerelease_in_ranges():
    assert matches("1.0.0-rc.10", ">=1.0.0-rc.2 <1.0.0")
    assert not matches("1.0.0-rc.1", ">=1.0.0-rc.2 <1.0.0")
