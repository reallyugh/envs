from rbaccheck import Authorizer


def role(name, ns, rules):
    return {"kind": "Role", "metadata": {"name": name, "namespace": ns}, "rules": rules}


def crole(name, rules, labels=None, aggregate=None):
    m = {"kind": "ClusterRole", "metadata": {"name": name}, "rules": rules}
    if labels:
        m["metadata"]["labels"] = labels
    if aggregate:
        m["aggregationRule"] = {"clusterRoleSelectors": [{"matchLabels": s} for s in aggregate]}
    return m


def rb(ns, kind, name, subjects, bname="b"):
    return {"kind": "RoleBinding", "metadata": {"name": bname, "namespace": ns},
            "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": kind, "name": name}, "subjects": subjects}


def crb(kind, name, subjects, bname="cb"):
    return {"kind": "ClusterRoleBinding", "metadata": {"name": bname},
            "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": kind, "name": name}, "subjects": subjects}


def user(name):
    return {"kind": "User", "name": name}


def rule(verbs, resources, groups=("",), names=None):
    r = {"apiGroups": list(groups), "resources": list(resources), "verbs": list(verbs)}
    if names:
        r["resourceNames"] = list(names)
    return r


READ_PODS = rule(["get", "list", "watch"], ["pods"])


def test_role_grants_only_in_its_namespace():
    a = Authorizer([role("reader", "team-a", [READ_PODS]), rb("team-a", "Role", "reader", [user("alice")]), None,
                    {"kind": "ConfigMap", "metadata": {"name": "x"}}])
    assert a.can("alice", "list", "pods", "team-a")
    assert not a.can("alice", "delete", "pods", "team-a")
    assert not a.can("alice", "list", "pods", "team-b")
    assert not a.can("alice", "list", "pods")


def test_cluster_role_binding_applies_everywhere():
    a = Authorizer([crole("node-reader", [rule(["get"], ["nodes"]), READ_PODS]),
                    crb("ClusterRole", "node-reader", [user("ops")])])
    assert a.can("ops", "get", "nodes")
    assert a.can("ops", "get", "pods", "anything")
    assert a.can("ops", "list", "pods")


def test_role_binding_to_cluster_role_is_namespace_scoped():
    a = Authorizer([crole("pod-reader", [READ_PODS]), rb("team-a", "ClusterRole", "pod-reader", [user("bob")])])
    assert a.can("bob", "get", "pods", "team-a")
    assert not a.can("bob", "get", "pods", "team-b")
    assert not a.can("bob", "get", "pods")


def test_wildcards():
    a = Authorizer([
        crole("admin-ish", [rule(["*"], ["*"], groups=["*"])]),
        crole("apps-all", [rule(["get"], ["*"], groups=["apps"])]),
        rb("team-a", "ClusterRole", "admin-ish", [user("root")]),
        crb("ClusterRole", "apps-all", [user("viewer")]),
    ])
    assert a.can("root", "delete", "deployments", "team-a", api_group="apps")
    assert a.can("root", "create", "pods/exec", "team-a")
    assert a.can("root", "patch", "widgets", "team-a", api_group="example.com")
    assert a.can("viewer", "get", "statefulsets", "x", api_group="apps")
    assert not a.can("viewer", "get", "pods", "x")
    assert not a.can("viewer", "list", "deployments", "x", api_group="apps")


def test_subresources():
    a = Authorizer([
        crole("c", [READ_PODS, rule(["update"], ["*/scale"], groups=["apps"]), rule(["get"], ["pods/log"])]),
        rb("ns", "ClusterRole", "c", [user("u")]),
    ])
    assert a.can("u", "get", "pods/log", "ns")
    assert not a.can("u", "create", "pods/exec", "ns")
    assert a.can("u", "update", "deployments/scale", "ns", api_group="apps")
    assert a.can("u", "update", "statefulsets/scale", "ns", api_group="apps")
    assert not a.can("u", "update", "deployments", "ns", api_group="apps")
    assert not a.can("u", "get", "pods/status", "ns")


def test_api_group_must_match():
    a = Authorizer([role("r", "ns", [rule(["get"], ["deployments"])]), rb("ns", "Role", "r", [user("u")])])
    assert not a.can("u", "get", "deployments", "ns", api_group="apps")
    assert a.can("u", "get", "deployments", "ns", api_group="")


def test_resource_names():
    a = Authorizer([role("r", "ns", [rule(["get", "update"], ["configmaps"], names=["app-config"])]),
                    rb("ns", "Role", "r", [user("u")])])
    assert a.can("u", "get", "configmaps", "ns", resource_name="app-config")
    assert not a.can("u", "get", "configmaps", "ns", resource_name="other")
    assert not a.can("u", "get", "configmaps", "ns")


def test_aggregated_cluster_role():
    a = Authorizer([
        crole("monitoring", [rule(["get"], ["services"])], aggregate=[{"rbac.example.com/aggregate-to-monitoring": "true"},
                                                                      {"rbac.example.com/extra": "yes"}]),
        crole("metrics-reader", [rule(["get", "list"], ["endpoints"])],
              labels={"rbac.example.com/aggregate-to-monitoring": "true", "other": "x"}),
        crole("pod-metrics", [rule(["list"], ["pods"])], labels={"rbac.example.com/extra": "yes"}),
        crole("unrelated", [rule(["delete"], ["secrets"])], labels={"rbac.example.com/aggregate-to-monitoring": "false"}),
        rb("team-a", "ClusterRole", "monitoring", [user("mon")]),
    ])
    assert a.can("mon", "get", "services", "team-a")
    assert a.can("mon", "list", "endpoints", "team-a")
    assert a.can("mon", "list", "pods", "team-a")
    assert not a.can("mon", "delete", "secrets", "team-a")
    assert not a.can("mon", "list", "endpoints", "team-b")


def test_service_account_subject():
    a = Authorizer([role("deploy", "build", [rule(["create"], ["deployments"], groups=["apps"])]),
                    rb("build", "Role", "deploy", [{"kind": "ServiceAccount", "name": "deployer", "namespace": "build"}])])
    assert a.can("system:serviceaccount:build:deployer", "create", "deployments", "build", api_group="apps")
    assert not a.can("deployer", "create", "deployments", "build", api_group="apps")
    assert not a.can("system:serviceaccount:other:deployer", "create", "deployments", "build", api_group="apps")


def test_implicit_and_explicit_groups():
    a = Authorizer([
        crole("discover", [rule(["get"], ["namespaces"])]),
        crole("pod-reader", [READ_PODS]),
        crole("editor", [rule(["update"], ["configmaps"])]),
        crb("ClusterRole", "discover", [{"kind": "Group", "name": "system:authenticated"}]),
        rb("build", "ClusterRole", "pod-reader", [{"kind": "Group", "name": "system:serviceaccounts:build"}]),
        crb("ClusterRole", "editor", [{"kind": "Group", "name": "devs"}], bname="cb2"),
    ])
    assert a.can("anyone", "get", "namespaces")
    assert a.can("system:serviceaccount:build:ci", "list", "pods", "build")
    assert not a.can("system:serviceaccount:test:ci", "list", "pods", "build")
    assert not a.can("carol", "update", "configmaps", "x")
    assert a.can("carol", "update", "configmaps", "x", groups=["devs"])


def test_missing_and_invalid_references_ignored():
    a = Authorizer([
        role("r", "other", [READ_PODS]),
        rb("ns", "Role", "r", [user("u")]),
        rb("ns", "ClusterRole", "does-not-exist", [user("u")], bname="b2"),
        role("local", "ns", [rule(["delete"], ["pods"])]),
        crb("Role", "local", [user("u")]),
    ])
    assert not a.can("u", "get", "pods", "ns")
    assert not a.can("u", "get", "pods", "other")
    assert not a.can("u", "delete", "pods", "ns")
