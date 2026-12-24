"""A small NetworkPolicy evaluator (Kubernetes semantics, no cluster, stdlib only).

Given the NetworkPolicy objects of a rendered manifest set, a topology (namespaces with labels, pods with labels and
named ports) and a list of candidate TCP/UDP ports, `allowed_flows` returns every (src pod, dst pod, port) the policies
let through. A flow is allowed when the destination's ingress side AND the source's egress side both allow it:

- a pod no policy selects for a direction is open in that direction;
- once a policy with that policyType selects the pod, only the union of the rules of the selecting policies is allowed;
- a rule with no `from`/`to` (or `{}`) matches every peer, a rule with no `ports` matches every port;
- a peer with both `namespaceSelector` and `podSelector` needs both to match (AND); separate peers are alternatives (OR);
- a `podSelector` alone means pods in the policy's own namespace; `ipBlock` never matches a pod here (no pod IPs).

Limits (stated, not hidden): no `endPort` ranges beyond the numeric check, no SCTP, no service/IP translation, no hostNetwork.
"""
from __future__ import annotations

from typing import Any


def _sel_matches(selector: dict | None, labels: dict[str, str]) -> bool:
    if selector is None:
        return False
    for k, v in (selector.get("matchLabels") or {}).items():
        if labels.get(k) != v:
            return False
    for expr in selector.get("matchExpressions") or []:
        key, op, vals = expr.get("key"), expr.get("operator"), expr.get("values") or []
        if op == "In":
            ok = key in labels and labels[key] in vals
        elif op == "NotIn":
            ok = key not in labels or labels[key] not in vals
        elif op == "Exists":
            ok = key in labels
        elif op == "DoesNotExist":
            ok = key not in labels
        else:
            ok = False
        if not ok:
            return False
    return True


def _port_matches(rule_ports: list[dict] | None, port: int, proto: str, named: dict[str, int]) -> bool:
    if not rule_ports:
        return True
    for p in rule_ports:
        if (p.get("protocol") or "TCP") != proto:
            continue
        want = p.get("port")
        if want is None:
            return True
        if isinstance(want, str):
            want = named.get(want)
            if want is None:
                continue
        end = p.get("endPort")
        if end is not None:
            if want <= port <= end:
                return True
        elif want == port:
            return True
    return False


def _peer_matches(peer: dict, policy_ns: str, other: dict, namespaces: dict[str, dict[str, str]]) -> bool:
    """other: a pod dict {namespace, labels}."""
    if "ipBlock" in peer and "namespaceSelector" not in peer and "podSelector" not in peer:
        return False
    ns_sel, pod_sel = peer.get("namespaceSelector"), peer.get("podSelector")
    if ns_sel is None and pod_sel is None:
        return False
    if ns_sel is not None:
        if not _sel_matches(ns_sel, namespaces.get(other["namespace"], {})):
            return False
    elif other["namespace"] != policy_ns:
        return False
    if pod_sel is not None and not _sel_matches(pod_sel, other["labels"]):
        return False
    return True


def _policy_types(spec: dict) -> set[str]:
    types = set(spec.get("policyTypes") or [])
    if not types:
        types = {"Ingress"}
        if spec.get("egress"):
            types.add("Egress")
    return types


def _direction_allows(policies: list[dict], direction: str, me: dict, peer_pod: dict, port: int, proto: str,
                      namespaces: dict[str, dict[str, str]], default_ns: str) -> bool:
    """Is traffic between `me` (the pod the direction applies to) and `peer_pod` allowed in `direction`?"""
    selected = False
    for pol in policies:
        ns = (pol.get("metadata") or {}).get("namespace") or default_ns
        spec = pol.get("spec") or {}
        if ns != me["namespace"] or direction not in _policy_types(spec):
            continue
        if not _sel_matches(spec.get("podSelector") or {}, me["labels"]):
            continue
        selected = True
        rules = spec.get("ingress" if direction == "Ingress" else "egress") or []
        for rule in rules:
            rule = rule or {}
            peers = rule.get("from" if direction == "Ingress" else "to")
            if peers and not any(_peer_matches(p, ns, peer_pod, namespaces) for p in peers):
                continue
            # named ports resolve against the pod that receives the traffic
            named = (me if direction == "Ingress" else peer_pod).get("ports") or {}
            if _port_matches(rule.get("ports"), port, proto, named):
                return True
    return not selected


def allowed_flows(policies: list[dict], namespaces: dict[str, dict[str, str]], pods: list[dict], ports: list[int],
                  proto: str = "TCP", default_ns: str = "default") -> set[tuple[str, str, int]]:
    """pods: [{name, namespace, labels, ports?}]; returns {("ns/src", "ns/dst", port)}."""
    ns_labels = {n: {"kubernetes.io/metadata.name": n, **(labels or {})} for n, labels in namespaces.items()}
    netpols = [p for p in policies if p.get("kind") == "NetworkPolicy"]
    out: set[tuple[str, str, int]] = set()
    for src in pods:
        for dst in pods:
            if src is dst:
                continue
            for port in ports:
                if (_direction_allows(netpols, "Egress", src, dst, port, proto, ns_labels, default_ns)
                        and _direction_allows(netpols, "Ingress", dst, src, port, proto, ns_labels, default_ns)):
                    out.add((f"{src['namespace']}/{src['name']}", f"{dst['namespace']}/{dst['name']}", port))
    return out


def probe_ports(policies: list[dict], spec: dict[str, Any]) -> list[int]:
    """The spec's ports, 1 and 65535, every port a policy mentions and its neighbours, and every named port the pods define.

    A rule can only change behaviour at those boundaries, so a port the spec never listed (a wider range, a neighbour of the
    allowed port, "all ports") cannot slip through unnoticed.
    """
    probes = {int(p) for p in spec["ports"]} | {1, 65535}
    for pod in spec["pods"]:
        probes |= {int(v) for v in (pod.get("ports") or {}).values()}
    for pol in policies:
        if pol.get("kind") != "NetworkPolicy":
            continue
        for direction in ("ingress", "egress"):
            for rule in (pol.get("spec") or {}).get(direction) or []:
                for p in (rule or {}).get("ports") or []:
                    for v in (p.get("port"), p.get("endPort")):
                        if isinstance(v, int):
                            probes |= {v - 1, v, v + 1}
    return sorted(x for x in probes if 1 <= x <= 65535)


def check(policies: list[dict], spec: dict[str, Any]) -> tuple[bool, str]:
    """spec: {namespaces, pods, ports, expected_allowed: [[src, dst, port], ...], dst_namespaces?} -> (ok, detail)."""
    ports = probe_ports(policies, spec)
    got = allowed_flows(policies, spec["namespaces"], spec["pods"], ports, default_ns=spec.get("default_namespace", "default"))
    scope = spec.get("dst_namespaces")   # only judge flows into these namespaces (the others have no policy under test)
    if scope:
        got = {f for f in got if f[1].split("/")[0] in scope}
    want = {(s, d, int(p)) for s, d, p in spec["expected_allowed"]}
    extra, missing = sorted(got - want), sorted(want - got)
    if not extra and not missing:
        return True, f"{len(got)} flow(s) allowed, exactly as required"
    parts = []
    if missing:
        parts.append(f"blocked but required: {missing[:6]}")
    if extra:
        parts.append(f"allowed but must be denied: {extra[:6]}{' ...' if len(extra) > 6 else ''} ({len(extra)} in all)")
    return False, "; ".join(parts)
