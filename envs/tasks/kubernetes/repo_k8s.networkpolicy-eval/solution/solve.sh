#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/netpolsim/evaluate.py")"
cat > "$APP_DIR/netpolsim/evaluate.py" <<'PYEOF'
"""Evaluate Kubernetes NetworkPolicies over a static set of pods."""

from .selectors import selector_matches

NS_LABEL = "kubernetes.io/metadata.name"


class Cluster:
    def __init__(self, namespaces, pods, policies):
        self.ns_labels = {name: {**(labels or {}), NS_LABEL: name} for name, labels in namespaces.items()}
        self.pods = {f"{p['namespace']}/{p['name']}": p for p in pods}
        self.policies = policies

    def _namespace_labels(self, ns):
        return self.ns_labels.get(ns, {NS_LABEL: ns})

    @staticmethod
    def _types(policy):
        spec = policy.get("spec") or {}
        if spec.get("policyTypes"):
            return set(spec["policyTypes"])
        types = {"Ingress"}
        if "egress" in spec:
            types.add("Egress")
        return types

    def _selects(self, policy, direction, pod):
        spec = policy.get("spec") or {}
        return (policy["metadata"]["namespace"] == pod["namespace"]
                and direction in self._types(policy)
                and selector_matches(spec.get("podSelector") or {}, pod.get("labels")))

    def _peer_matches(self, peer, policy_ns, other):
        if "ipBlock" in peer:
            return False
        pod_sel = peer.get("podSelector")
        ns_sel = peer.get("namespaceSelector")
        if pod_sel is None and ns_sel is None:
            return False
        if ns_sel is None:
            if other["namespace"] != policy_ns:
                return False
        elif not selector_matches(ns_sel, self._namespace_labels(other["namespace"])):
            return False
        if pod_sel is not None and not selector_matches(pod_sel, other.get("labels")):
            return False
        return True

    @staticmethod
    def _ports_match(ports, port, protocol):
        if not ports:
            return True
        for p in ports:
            if (p.get("protocol") or "TCP") != protocol:
                continue
            start = p.get("port")
            if start is None:
                return True
            end = p.get("endPort", start)
            if start <= port <= end:
                return True
        return False

    def _side_allows(self, target, other, port, protocol, direction):
        rules_key, peers_key = ("ingress", "from") if direction == "Ingress" else ("egress", "to")
        selecting = [p for p in self.policies if self._selects(p, direction, target)]
        if not selecting:
            return True
        for policy in selecting:
            ns = policy["metadata"]["namespace"]
            for rule in (policy.get("spec") or {}).get(rules_key) or []:
                peers = rule.get(peers_key)
                if peers and not any(self._peer_matches(pe, ns, other) for pe in peers):
                    continue
                if self._ports_match(rule.get("ports"), port, protocol):
                    return True
        return False

    def allowed(self, src, dst, port, protocol="TCP"):
        s, d = self.pods[src], self.pods[dst]
        return (self._side_allows(s, d, port, protocol, "Egress")
                and self._side_allows(d, s, port, protocol, "Ingress"))
PYEOF
