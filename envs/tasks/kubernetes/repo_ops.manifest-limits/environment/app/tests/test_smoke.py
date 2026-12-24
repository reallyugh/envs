from kubelint import check


def test_ignores_configmap():
    assert check({"kind": "ConfigMap", "metadata": {"name": "x"}}) == []
