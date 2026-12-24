import pytest

from kselect import matches, parse_selector, select


def expr(key, op, values=None):
    e = {"key": key, "operator": op}
    if values is not None:
        e["values"] = values
    return e


def test_match_labels_and_in():
    sel = {"matchLabels": {"app": "web"}, "matchExpressions": [expr("env", "In", ["prod", "staging"])]}
    assert matches(sel, {"app": "web", "env": "prod"})
    assert not matches(sel, {"app": "web", "env": "dev"})
    assert not matches(sel, {"app": "web"})


def test_notin_matches_missing_key():
    sel = {"matchExpressions": [expr("tier", "NotIn", ["cache"])]}
    assert matches(sel, {})
    assert matches(sel, {"tier": "frontend"})
    assert not matches(sel, {"tier": "cache"})
    assert matches(sel, None)


def test_exists_and_does_not_exist():
    sel = {"matchExpressions": [expr("team", "Exists"), expr("legacy", "DoesNotExist")]}
    assert matches(sel, {"team": ""})
    assert not matches(sel, {"team": "a", "legacy": "true"})
    assert not matches(sel, {})


def test_empty_selector_matches_all_none_matches_nothing():
    assert matches({}, {"a": "b"})
    assert matches({"matchLabels": {}, "matchExpressions": []}, {})
    assert not matches(None, {"a": "b"})
    assert not matches(None, {})


@pytest.mark.parametrize("bad", [
    {"matchExpressions": [expr("a", "In", [])]},
    {"matchExpressions": [expr("a", "NotIn")]},
    {"matchExpressions": [expr("a", "Exists", ["x"])]},
    {"matchExpressions": [expr("a", "in", ["x"])]},
    {"matchLabels": {"z": "1"}, "matchExpressions": [expr("b", "In", [])]},
])
def test_structured_validation(bad):
    with pytest.raises(ValueError):
        matches(bad, {})


def test_parse_equality_forms():
    assert parse_selector("a=b, c==d ,e!=f") == {"matchExpressions": [
        expr("a", "In", ["b"]), expr("c", "In", ["d"]), expr("e", "NotIn", ["f"])]}


def test_parse_set_and_existence_forms():
    assert parse_selector("env in (prod, staging),tier notin(cache),!legacy, team") == {"matchExpressions": [
        expr("env", "In", ["prod", "staging"]),
        expr("tier", "NotIn", ["cache"]),
        expr("legacy", "DoesNotExist"),
        expr("team", "Exists"),
    ]}
    assert parse_selector("app.kubernetes.io/name in (web)") == {"matchExpressions": [
        expr("app.kubernetes.io/name", "In", ["web"])]}


def test_parse_empty_and_empty_value():
    assert parse_selector("") == {"matchExpressions": []}
    assert parse_selector("   ") == {"matchExpressions": []}
    sel = parse_selector("a=")
    assert sel == {"matchExpressions": [expr("a", "In", [""])]}
    assert matches(sel, {"a": ""})
    assert not matches(sel, {})


@pytest.mark.parametrize("bad", ["a=b,", ",a", "a,,b", "a in ()", "a in (x,)", "a in (x", "a in x)",
                                 "a in x", "=b", "!", "a=b=c", "a b", "a!=(x)"])
def test_parse_errors(bad):
    with pytest.raises(ValueError):
        parse_selector(bad)


def test_string_selector_end_to_end():
    sel = parse_selector("a=b,c!=d,e in (x,y),!f")
    assert matches(sel, {"a": "b", "e": "y"})
    assert matches(sel, {"a": "b", "c": "z", "e": "x"})
    assert not matches(sel, {"a": "b", "c": "d", "e": "x"})
    assert not matches(sel, {"a": "b", "e": "x", "f": "1"})
    assert not matches(sel, {"a": "b", "e": "w"})


def test_select_objects():
    objs = [
        {"metadata": {"name": "p1", "labels": {"app": "web", "env": "prod"}}},
        {"metadata": {"name": "p2"}},
        {"metadata": {"name": "p3", "labels": {"app": "web", "env": "dev"}}},
        {"metadata": {"name": "p4", "labels": {"app": "db"}}},
    ]
    assert select("app=web,env notin (dev)", objs) == ["p1"]
    assert select("!app", objs) == ["p2"]
    assert select("env!=prod", objs) == ["p2", "p3", "p4"]
    assert select({}, objs) == ["p1", "p2", "p3", "p4"]
    assert select(None, objs) == []
    assert select({"matchExpressions": [expr("app", "In", ["db", "web"])]}, objs) == ["p1", "p3", "p4"]
