import pytest

from netpolsim import Cluster

NAMESPACES = {"prod": {"env": "prod"}, "dev": {"env": "dev"}, "monitoring": {"team": "obs"}}
PODS = [
    {"name": "web", "namespace": "prod", "labels": {"app": "web"}},
    {"name": "db", "namespace": "prod", "labels": {"app": "db"}},
    {"name": "api", "namespace": "prod", "labels": {"app": "api"}},
    {"name": "web", "namespace": "dev", "labels": {"app": "web"}},
    {"name": "prom", "namespace": "dev", "labels": {"app": "prom"}},
    {"name": "tool", "namespace": "dev"},
    {"name": "prom", "namespace": "monitoring", "labels": {"app": "prom"}},
    {"name": "grafana", "namespace": "monitoring", "labels": {"app": "grafana"}},
    {"name": "job", "namespace": "batch", "labels": {"app": "job"}},
]


def pol(ns, spec, name="p"):
    return {"kind": "NetworkPolicy", "metadata": {"name": name, "namespace": ns}, "spec": spec}


def db_ingress(peers, ports=None):
    rule = {"from": peers}
    if ports is not None:
        rule["ports"] = ports
    return pol("prod", {"podSelector": {"matchLabels": {"app": "db"}}, "ingress": [rule]})


def cluster(*policies):
    return Cluster(NAMESPACES, PODS, list(policies))


def test_no_policies_allow_all():
    c = cluster()
    assert c.allowed("dev/tool", "prod/db", 5432)
    assert c.allowed("prod/db", "batch/job", 1, "UDP")


def test_default_deny_ingress_leaves_egress_open():
    c = cluster(pol("prod", {"podSelector": {}, "policyTypes": ["Ingress"]}))
    assert not c.allowed("prod/api", "prod/db", 5432)
    assert not c.allowed("dev/web", "prod/web", 80)
    assert c.allowed("prod/db", "dev/web", 80)


def test_pod_selector_peer_is_limited_to_policy_namespace():
    c = cluster(db_ingress([{"podSelector": {"matchLabels": {"app": "web"}}}]))
    assert c.allowed("prod/web", "prod/db", 5432)
    assert not c.allowed("dev/web", "prod/db", 5432)
    assert not c.allowed("prod/api", "prod/db", 5432)


def test_namespace_and_pod_selector_in_one_peer_are_anded():
    c = cluster(db_ingress([{"namespaceSelector": {"matchLabels": {"team": "obs"}},
                             "podSelector": {"matchLabels": {"app": "prom"}}}]))
    assert c.allowed("monitoring/prom", "prod/db", 9187)
    assert not c.allowed("dev/prom", "prod/db", 9187)
    assert not c.allowed("monitoring/grafana", "prod/db", 9187)


def test_separate_peers_are_ored():
    c = cluster(db_ingress([{"namespaceSelector": {"matchLabels": {"team": "obs"}}},
                            {"podSelector": {"matchLabels": {"app": "api"}}}]))
    assert c.allowed("monitoring/grafana", "prod/db", 5432)
    assert c.allowed("prod/api", "prod/db", 5432)
    assert not c.allowed("dev/prom", "prod/db", 5432)
    assert not c.allowed("prod/web", "prod/db", 5432)


def test_empty_namespace_selector_matches_all_namespaces():
    c = cluster(db_ingress([{"namespaceSelector": {}, "podSelector": {"matchLabels": {"app": "web"}}}]))
    assert c.allowed("dev/web", "prod/db", 5432)
    assert c.allowed("prod/web", "prod/db", 5432)
    assert not c.allowed("dev/tool", "prod/db", 5432)


def test_implicit_namespace_name_label():
    c = cluster(db_ingress([
        {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "dev"}}},
        {"namespaceSelector": {"matchExpressions": [{"key": "kubernetes.io/metadata.name", "operator": "In", "values": ["batch"]}]}},
    ]))
    assert c.allowed("dev/tool", "prod/db", 5432)
    assert c.allowed("batch/job", "prod/db", 5432)
    assert not c.allowed("monitoring/prom", "prod/db", 5432)


def test_ports_protocol_and_end_port():
    c = cluster(db_ingress([], [{"port": 5432}, {"protocol": "UDP", "port": 53}, {"port": 8000, "endPort": 8080}]))
    assert c.allowed("prod/web", "prod/db", 5432)
    assert not c.allowed("prod/web", "prod/db", 5432, "UDP")
    assert c.allowed("prod/web", "prod/db", 53, "UDP")
    assert not c.allowed("prod/web", "prod/db", 53)
    assert c.allowed("prod/web", "prod/db", 8000)
    assert c.allowed("prod/web", "prod/db", 8080)
    assert not c.allowed("prod/web", "prod/db", 8081)


def test_port_entry_without_number_matches_whole_protocol():
    c = cluster(db_ingress([{"podSelector": {}}], [{"protocol": "UDP"}]))
    assert c.allowed("prod/web", "prod/db", 1, "UDP")
    assert c.allowed("prod/web", "prod/db", 65535, "UDP")
    assert not c.allowed("prod/web", "prod/db", 5432)


def test_rule_without_peers_allows_any_source_on_port():
    c = cluster(pol("prod", {"podSelector": {"matchLabels": {"app": "web"}}, "ingress": [{"ports": [{"port": 80}]}]}))
    assert c.allowed("dev/tool", "prod/web", 80)
    assert c.allowed("batch/job", "prod/web", 80)
    assert not c.allowed("dev/tool", "prod/web", 81)


def test_explicit_egress_type_without_rules_denies_egress():
    c = cluster(pol("prod", {"podSelector": {"matchLabels": {"app": "web"}}, "policyTypes": ["Ingress", "Egress"],
                             "ingress": [{}]}))
    assert not c.allowed("prod/web", "prod/db", 5432)
    assert not c.allowed("prod/web", "dev/web", 80)
    assert c.allowed("dev/web", "prod/web", 80)
    assert c.allowed("prod/db", "prod/api", 80)


def test_egress_only_policy_does_not_isolate_ingress():
    c = cluster(pol("prod", {"podSelector": {"matchLabels": {"app": "web"}}, "policyTypes": ["Egress"],
                             "egress": [{"to": [{"podSelector": {"matchLabels": {"app": "db"}}}], "ports": [{"port": 5432}]}]}))
    assert c.allowed("prod/api", "prod/web", 8080)
    assert c.allowed("dev/tool", "prod/web", 8080)
    assert c.allowed("prod/web", "prod/db", 5432)
    assert not c.allowed("prod/web", "prod/db", 5433)
    assert not c.allowed("prod/web", "prod/api", 80)


def test_default_types_with_egress_section_isolate_both_directions():
    c = cluster(pol("prod", {"podSelector": {"matchLabels": {"app": "api"}},
                             "egress": [{"to": [{"namespaceSelector": {"matchLabels": {"env": "dev"}}}]}]}))
    assert c.allowed("prod/api", "dev/web", 80)
    assert not c.allowed("prod/api", "prod/db", 5432)
    assert not c.allowed("prod/web", "prod/api", 80)


def test_both_sides_must_allow_and_policies_union():
    c = cluster(
        db_ingress([{"podSelector": {"matchLabels": {"app": "web"}}}]),
        pol("prod", {"podSelector": {"matchLabels": {"app": "db"}}, "ingress": [{"from": [{"podSelector": {"matchLabels": {"app": "api"}}}]}]}, name="q"),
        pol("prod", {"podSelector": {"matchLabels": {"app": "api"}}, "policyTypes": ["Egress"], "egress": [{"to": [{"podSelector": {"matchLabels": {"app": "web"}}}]}]}, name="r"),
    )
    assert c.allowed("prod/web", "prod/db", 5432)
    assert not c.allowed("prod/api", "prod/db", 5432)
    assert c.allowed("prod/api", "prod/web", 80)


def test_ip_block_peer_and_policy_in_other_namespace():
    c = cluster(
        db_ingress([{"ipBlock": {"cidr": "0.0.0.0/0"}}]),
        pol("dev", {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]}),
    )
    assert not c.allowed("prod/web", "prod/db", 5432)
    assert c.allowed("prod/web", "prod/api", 80)
    assert not c.allowed("dev/web", "prod/api", 80)
    with pytest.raises(KeyError):
        c.allowed("prod/nope", "prod/db", 5432)
