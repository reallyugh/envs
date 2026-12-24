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

    def _affects(self, policy, direction):
        spec = policy.get("spec") or {}
        if direction == "Ingress":
            return True
        return "egress" in spec

    def _selects(self, policy, direction, pod):
        spec = policy.get("spec") or {}
        return (policy["metadata"]["namespace"] == pod["namespace"]
                and self._affects(policy, direction)
                and selector_matches(spec.get("podSelector") or {}, pod.get("labels")))

    def _peer_matches(self, peer, policy_ns, other):
        if "ipBlock" in peer:
            return False
        if "namespaceSelector" in peer and selector_matches(
                peer["namespaceSelector"], self._namespace_labels(other["namespace"])):
            return True
        if "podSelector" in peer and selector_matches(peer["podSelector"], other.get("labels")):
            return True
        return False

    def _ports_match(self, ports, port, protocol):
        if not ports:
            return True
        return any(p.get("port") in (None, port) for p in ports)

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
