from rbaccheck import Authorizer


def test_role_binding_basic():
    a = Authorizer([
        {"kind": "Role", "metadata": {"name": "r", "namespace": "ns"},
         "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get"]}]},
        {"kind": "RoleBinding", "metadata": {"name": "b", "namespace": "ns"},
         "roleRef": {"kind": "Role", "name": "r"}, "subjects": [{"kind": "User", "name": "alice"}]},
    ])
    assert a.can("alice", "get", "pods", "ns")
    assert not a.can("bob", "get", "pods", "ns")
