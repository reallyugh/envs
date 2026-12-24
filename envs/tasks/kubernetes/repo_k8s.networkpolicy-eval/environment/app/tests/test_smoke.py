from netpolsim import Cluster


def test_no_policies_allows_everything():
    c = Cluster({"a": {}}, [{"name": "x", "namespace": "a"}, {"name": "y", "namespace": "a"}], [])
    assert c.allowed("a/x", "a/y", 80)
