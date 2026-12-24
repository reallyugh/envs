from rollout import resolve


def test_integers_pass_through():
    assert resolve(10, 2, 1) == (2, 1)
