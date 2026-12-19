from fractions import Fraction

import pytest

from kquant import check_limits, compare, parse_quantity, to_bytes, to_millicores, total


def test_binary_and_decimal_suffixes():
    assert parse_quantity("1Ki") == 1024
    assert parse_quantity("1k") == 1000
    assert parse_quantity("1Gi") == 2 ** 30
    assert parse_quantity("1G") == 10 ** 9
    assert parse_quantity("123Mi") == 123 * 2 ** 20
    assert parse_quantity("2Ei") == 2 * 2 ** 60
    assert parse_quantity("128974848") == 128974848


def test_milli_versus_mega_and_small_units():
    assert parse_quantity("500m") == Fraction(1, 2)
    assert parse_quantity("5M") == 5 * 10 ** 6
    assert parse_quantity("100n") == Fraction(1, 10 ** 7)
    assert parse_quantity("250u") == Fraction(1, 4000)


def test_exponent_forms():
    assert parse_quantity("129e6") == 129 * 10 ** 6
    assert parse_quantity("1E3") == 1000
    assert parse_quantity("5e-1") == Fraction(1, 2)
    assert parse_quantity("12E+2") == 1200
    assert parse_quantity("1.5e3") == 1500


def test_exa_suffix_versus_exponent():
    assert parse_quantity("2E") == 2 * 10 ** 18
    assert parse_quantity("2E3") == 2000


def test_decimal_and_signed_numbers_are_exact():
    assert parse_quantity(".5") == Fraction(1, 2)
    assert parse_quantity("5.") == 5
    assert parse_quantity("+1.5") == Fraction(3, 2)
    assert parse_quantity("-250m") == Fraction(-1, 4)
    assert parse_quantity("0.1") == Fraction(1, 10)
    assert parse_quantity("1.1Gi") == Fraction(11, 10) * 2 ** 30


def test_numeric_inputs_from_yaml():
    assert parse_quantity(2) == 2
    assert parse_quantity(0.5) == Fraction(1, 2)
    assert parse_quantity(0.1) == Fraction(1, 10)
    assert parse_quantity(Fraction(7, 3)) == Fraction(7, 3)
    assert isinstance(parse_quantity("1.5"), Fraction)


@pytest.mark.parametrize("bad", ["", " 1", "1 ", "1K", "1KB", "1mi", "1e", "1.2.3", ".", "Gi",
                                 "abc", "1e3m", "1Gi ", "inf", "--1", "1 Gi", True, None, [1]])
def test_invalid(bad):
    with pytest.raises(ValueError):
        parse_quantity(bad)


def test_compare():
    assert compare("1Gi", "1G") == 1
    assert compare("1000m", "1") == 0
    assert compare("129e6", "129M") == 0
    assert compare("128974848", "129e6") == -1
    assert compare("0.1", "100m") == 0
    assert compare(0.3, "300m") == 0


def test_total_is_exact():
    assert total(["100m", "200m"]) == Fraction(3, 10)
    assert compare(total(["100m", "200m"]), "300m") == 0
    assert total(["0.1"] * 10) == 1
    assert total([]) == 0
    assert total(["1Gi", "512Mi", 1]) == 3 * 2 ** 29 + 1


def test_to_millicores_rounds_up():
    assert to_millicores("1.5m") == 2
    assert to_millicores("100u") == 1
    assert to_millicores("0.1") == 100
    assert to_millicores("1.1") == 1100
    assert to_millicores("250m") == 250
    assert to_millicores(2) == 2000


def test_to_bytes_rounds_up():
    assert to_bytes("1.5Ki") == 1536
    assert to_bytes("0.5") == 1
    assert to_bytes("1M") == 10 ** 6
    assert to_bytes("1e3") == 1000
    assert to_bytes("1.0000001k") == 1001


def test_check_limits():
    resources = {
        "requests": {"cpu": "1500m", "memory": "1Gi", "ephemeral-storage": "2G", "example.com/widget": 2},
        "limits": {"cpu": "1", "memory": "1G", "example.com/widget": "2"},
    }
    assert check_limits(resources) == [
        "cpu: request 1500m exceeds limit 1",
        "memory: request 1Gi exceeds limit 1G",
    ]
    assert check_limits({"requests": {"cpu": 2}, "limits": {"cpu": "2000m"}}) == []
    assert check_limits({"requests": {"cpu": "100m", "memory": "0.1"}, "limits": {"cpu": "1e-1", "memory": "100m"}}) == []
    assert check_limits({"limits": {"cpu": "1"}}) == []
