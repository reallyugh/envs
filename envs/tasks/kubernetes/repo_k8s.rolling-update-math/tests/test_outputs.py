import signal

import pytest

from rollout import resolve, simulate


@pytest.fixture(autouse=True)
def _time_limit():
    def boom(*_):
        raise TimeoutError("test exceeded 10s")
    old = signal.signal(signal.SIGALRM, boom)
    signal.alarm(10)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, old)


def test_defaults():
    assert resolve(10) == (3, 2)
    assert resolve(4) == (1, 1)
    assert resolve(1) == (1, 0)


def test_integers_and_mixed():
    assert resolve(10, 2, 0) == (2, 0)
    assert resolve(3, 0, 5) == (0, 5)
    assert resolve(10, "10%", 3) == (1, 3)


def test_percent_rounding_directions():
    assert resolve(5, "30%", "30%") == (2, 1)
    assert resolve(7, "10%", "10%") == (1, 0)
    assert resolve(200, "33%", "33%") == (66, 66)
    assert resolve(3, "34%", "66%") == (2, 1)


def test_surge_over_100_percent_allowed():
    assert resolve(4, "150%", "0%") == (6, 0)
    assert resolve(4, 0, "100%") == (0, 4)


def test_fencepost_when_both_round_to_zero():
    assert resolve(1, 0, "50%") == (0, 1)
    assert resolve(0) == (0, 1)
    assert resolve(3, "0%", "10%") == (0, 1)


@pytest.mark.parametrize("surge,unavailable", [(0, 0), ("0%", 0), (0, "0%"), ("0%", "0%")])
def test_both_zero_is_invalid(surge, unavailable):
    with pytest.raises(ValueError):
        resolve(10, surge, unavailable)


@pytest.mark.parametrize("surge,unavailable", [
    ("25", "25%"), ("25%", "5"), ("-5%", "25%"), ("abc", 1), ("25 %", 1), (1.5, 1), (True, 1), (1, False),
    (-1, 1), (1, "101%"), ("%", 1), (1, None),
])
def test_invalid_values(surge, unavailable):
    with pytest.raises(ValueError):
        resolve(10, surge, unavailable)


def test_invalid_replicas():
    for bad in (-1, True, "3", 2.0):
        with pytest.raises(ValueError):
            resolve(bad)


def test_simulate_surge_only():
    assert simulate(3, 1, 0) == [
        (3, 1, 0), (2, 1, 1), (2, 2, 1), (1, 2, 2), (1, 3, 2), (0, 3, 3)]


def test_simulate_unavailable_only():
    assert simulate(3, 0, 1) == [
        (2, 0, 0), (2, 1, 0), (1, 1, 1), (1, 2, 1), (0, 2, 2), (0, 3, 2), (0, 3, 3)]


def test_simulate_defaults_and_percentages():
    assert simulate(4) == [(3, 1, 0), (2, 2, 1), (1, 3, 2), (0, 4, 3), (0, 4, 4)]
    assert simulate(10, "50%", "0%") == [(10, 5, 0), (5, 5, 5), (5, 10, 5), (0, 10, 10)]


def test_simulate_zero_replicas_and_fencepost():
    assert simulate(0) == []
    assert simulate(1, 0, "50%") == [(0, 0, 0), (0, 1, 0), (0, 1, 1)]


@pytest.mark.parametrize("replicas,surge,unavailable", [
    (5, "25%", "25%"), (6, 2, 1), (7, "40%", 0), (9, 0, "34%"), (12, 3, 4), (2, "100%", "100%")])
def test_simulate_invariants(replicas, surge, unavailable):
    s, u = resolve(replicas, surge, unavailable)
    steps = simulate(replicas, surge, unavailable)
    assert steps[-1] == (0, replicas, replicas)
    for old, new, ready in steps:
        assert old + ready >= replicas - u
        assert old + new <= replicas + s
        assert 0 <= ready <= new <= replicas


def test_simulate_validates():
    with pytest.raises(ValueError):
        simulate(5, 0, 0)
