import copy

from valuesmerge import apply_sets, merge, parse_set


def test_deep_merge_lists_replaced_and_none_deletes():
    a = {"image": {"repo": "x", "tag": "1"}, "ports": [80, 443], "debug": True, "keep": {"n": [1]}}
    b = {"image": {"tag": "2"}, "ports": [8080], "debug": None, "missing": None}
    snap_a, snap_b = copy.deepcopy(a), copy.deepcopy(b)
    out = merge(a, b, {"image": {"pullPolicy": "Always"}})
    assert out == {"image": {"repo": "x", "tag": "2", "pullPolicy": "Always"}, "ports": [8080], "keep": {"n": [1]}}
    assert a == snap_a and b == snap_b
    out["keep"]["n"].append(2)
    out["image"]["repo"] = "changed"
    assert a == snap_a


def test_parse_set_values():
    assert parse_set("a.b=true") == {"a": {"b": True}}
    assert parse_set("a.b=FALSE") == {"a": {"b": False}}
    assert parse_set("replicas=-3") == {"replicas": -3}
    assert parse_set('tag="007"') == {"tag": "007"}
    assert parse_set('flag="true"') == {"flag": "true"}
    assert parse_set("x=null") == {"x": None}
    assert parse_set("url=http://h/?a=b") == {"url": "http://h/?a=b"}
    assert parse_set("v=1.5") == {"v": "1.5"}


def test_parse_set_escaped_dot_and_index():
    assert parse_set(r"ingress.annotations.kubernetes\.io/ingress-class=nginx") == {
        "ingress": {"annotations": {"kubernetes.io/ingress-class": "nginx"}}}
    assert parse_set("a.c[1]=x") == {"a": {"c": [None, "x"]}}
    assert parse_set("env[0].name=FOO") == {"env": [{"name": "FOO"}]}


def test_apply_sets_replaces_dict_list_elements():
    values = {"env": [{"name": "OLD", "value": "x"}, {"name": "B", "value": "y"}]}
    snap = copy.deepcopy(values)
    out = apply_sets(values, ["env[0].name=NEW"])
    assert out == {"env": [{"name": "NEW"}, {"name": "B", "value": "y"}]}
    assert values == snap
    out = apply_sets(values, ["env[1].name=Z", "env[1].extra=1"])
    assert out == {"env": [{"name": "OLD", "value": "x"}, {"extra": 1}]}


def test_apply_sets():
    values = {"a": {"c": [1, 2, 3], "d": 1}, "drop": "me"}
    snap = copy.deepcopy(values)
    out = apply_sets(values, ["a.c[1]=9", "drop=null", "a.c[4]=5", r"x\.y=1"])
    assert out == {"a": {"c": [1, 9, 3, None, 5], "d": 1}, "x.y": 1}
    assert values == snap
