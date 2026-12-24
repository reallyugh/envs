from verspec import compare, matches


def test_basic_compare():
    assert compare("1.2.3", "1.2.4") == -1
    assert compare("2.0.0", "2.0.0") == 0


def test_basic_range():
    assert matches("1.4.2", ">=1.2.0 <1.5.0")
    assert not matches("1.5.0", ">=1.2.0 <1.5.0")
