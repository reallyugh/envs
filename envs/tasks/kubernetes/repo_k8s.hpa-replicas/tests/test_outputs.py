import pytest

from hpacalc import desired_replicas, replicas_for_utilization


def pods(*specs):
    """specs: (request, usage, ready) tuples."""
    return [{"name": f"p{i}", "request": r, "usage": u, "ready": ready} for i, (r, u, ready) in enumerate(specs)]


def same(n, request, usage, ready=True):
    return [(request, usage, ready)] * n


def test_scale_up_and_down():
    assert replicas_for_utilization(4, pods(*same(4, 100, 90)), 60) == 6
    assert replicas_for_utilization(10, pods(*same(10, 200, 60)), 60) == 5


def test_tolerance_keeps_current():
    assert replicas_for_utilization(10, pods(*same(10, 100, 63)), 60) == 10
    assert replicas_for_utilization(10, pods(*same(10, 100, 57)), 60) == 10
    assert replicas_for_utilization(7, pods(*same(10, 100, 63)), 60) == 7


def test_custom_tolerance():
    assert replicas_for_utilization(10, pods(*same(10, 100, 63)), 60, tolerance=0.0) == 11
    assert replicas_for_utilization(10, pods(*same(10, 100, 75)), 60, tolerance=0.3) == 10


def test_utilization_uses_summed_requests():
    assert replicas_for_utilization(2, pods((100, 100, True), (400, 100, True)), 20) == 4


def test_utilization_is_truncated_to_integer_percent():
    assert replicas_for_utilization(3, pods((100, 66, True), (100, 66, True), (100, 67, True)), 33) == 6


def test_missing_pods_on_scale_down_count_as_full_request():
    p = pods(*same(4, 100, 10), (100, None, True), (100, None, False))
    assert replicas_for_utilization(6, p, 50) == 5


def test_missing_pods_on_scale_up_count_as_zero_and_can_cancel():
    p = pods(*same(2, 100, 72), *same(2, 100, None))
    assert replicas_for_utilization(4, p, 60) == 4
    p2 = pods(*same(3, 100, 150), (100, None, True))
    assert replicas_for_utilization(4, p2, 50) == 9


def test_unready_pods_count_as_zero_on_scale_up():
    p = pods(*same(2, 100, 100), *same(2, 100, 100, False))
    assert replicas_for_utilization(4, p, 50) == 4
    p2 = pods(*same(2, 100, 200), *same(2, 100, 500, False))
    assert replicas_for_utilization(4, p2, 50) == 8


def test_unready_pods_ignored_on_scale_down():
    p = pods(*same(2, 100, 10), *same(2, 100, 90, False))
    assert replicas_for_utilization(4, p, 50) == 1


def test_errors():
    with pytest.raises(ValueError):
        replicas_for_utilization(2, pods(*same(2, 100, None)), 50)
    with pytest.raises(ValueError):
        replicas_for_utilization(2, pods(*same(2, 100, 50, False)), 50)
    with pytest.raises(ValueError):
        replicas_for_utilization(2, pods((0, 50, True)), 50)
    with pytest.raises(ValueError):
        replicas_for_utilization(2, pods((100, 50, True)), 0)


def test_ready_defaults_to_true():
    p = [{"name": "a", "request": 100, "usage": 100}, {"name": "b", "request": 100, "usage": 100}]
    assert replicas_for_utilization(2, p, 50) == 4


def test_desired_replicas_clamps():
    assert desired_replicas(4, pods(*same(4, 100, 90)), 30, 1, 10) == 10
    assert desired_replicas(10, pods(*same(10, 100, 6)), 60, 3, 20) == 3
    assert desired_replicas(10, pods(*same(10, 100, 63)), 60, 12, 20) == 12


def test_zero_current_replicas_disables_scaling():
    assert desired_replicas(0, pods(*same(2, 100, 100)), 50, 1, 10) == 0
    assert desired_replicas(0, [], 50, 1, 10) == 0
