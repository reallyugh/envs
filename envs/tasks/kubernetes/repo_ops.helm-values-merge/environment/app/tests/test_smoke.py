from valuesmerge import merge


def test_simple_override():
    assert merge({"a": 1}, {"a": 2}) == {"a": 2}
