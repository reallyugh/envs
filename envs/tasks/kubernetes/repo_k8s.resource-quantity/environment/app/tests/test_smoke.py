from kquant import compare, parse_quantity


def test_basic():
    assert parse_quantity("2") == 2
    assert compare("1Gi", "1Mi") == 1
