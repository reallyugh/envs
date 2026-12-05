import functools

import pytest

from semver_cmp import compare, max_satisfying, parse


def test_spec_precedence_chain():
    chain = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2",
             "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0"]
    for lo, hi in zip(chain, chain[1:]):
        assert compare(lo, hi) == -1, (lo, hi)
        assert compare(hi, lo) == 1, (hi, lo)


def test_release_beats_prerelease():
    assert compare("2.0.0", "2.0.0-rc.9") == 1
    assert compare("2.0.0-rc.9", "2.0.0") == -1


def test_numeric_identifiers_compare_numerically_and_below_alnum():
    assert compare("1.0.0-2", "1.0.0-10") == -1
    assert compare("1.0.0-99", "1.0.0-a") == -1
    assert compare("1.0.0-rc.1", "1.0.0-rc.1.0") == -1


def test_build_metadata_ignored_for_precedence():
    assert compare("1.0.0+build.9", "1.0.0+build.1") == 0
    assert compare("1.0.0-rc.1+x", "1.0.0-rc.1+y") == 0
    assert compare("1.0.1+a", "1.0.0+z") == 1


def test_sorting_is_total():
    vs = ["1.0.0", "1.0.0-rc.1", "0.9.9", "1.0.0-beta.11", "1.0.0-beta.2", "1.0.0+meta"]
    out = sorted(vs, key=functools.cmp_to_key(compare))
    assert out[:4] == ["0.9.9", "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1"]
    assert set(out[4:]) == {"1.0.0", "1.0.0+meta"}


def test_max_satisfying_skips_prereleases_by_default():
    vs = ["1.2.0", "1.3.0-rc.1", "1.2.9", "v1.2.10"]
    assert max_satisfying(vs) == "v1.2.10"
    assert max_satisfying(vs, include_prerelease=True) == "1.3.0-rc.1"
    assert max_satisfying(["2.0.0-alpha"]) is None


def test_invalid():
    for bad in ["1.2", "1.2.3.4", "01.2.3x", "", "1.2.3-"]:
        with pytest.raises(ValueError):
            parse(bad)
