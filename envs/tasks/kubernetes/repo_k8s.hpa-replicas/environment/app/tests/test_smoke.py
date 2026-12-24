from hpacalc import desired_replicas


def test_double_load_doubles_replicas():
    pods = [{"name": f"p{i}", "request": 100, "usage": 100} for i in range(2)]
    assert desired_replicas(2, pods, 50, 1, 10) == 4
