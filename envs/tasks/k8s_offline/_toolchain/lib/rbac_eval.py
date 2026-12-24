"""A small RBAC evaluator (no cluster, stdlib only).

`Authorizer(docs).can(subject, verb, group, resource, namespace)` answers the question the API server would, from the
Role / ClusterRole / RoleBinding / ClusterRoleBinding objects in a rendered manifest set:

- ClusterRoleBinding + ClusterRole grants everywhere (and on cluster-scoped resources);
- RoleBinding + Role, or RoleBinding + ClusterRole, grants only in the binding's namespace;
- a roleRef to a role that is not in the manifest set grants nothing (and is reported by `dangling_roleRefs`);
- subjects match a ServiceAccount directly, or via the groups every ServiceAccount belongs to (system:serviceaccounts,
  system:serviceaccounts:<ns>, system:authenticated);
- `*` in verbs, resources or apiGroups matches anything; `resourceNames` rules only match when a name is queried.

Subjects are written "ServiceAccount:<ns>/<name>". `check` compares the whole permission universe described by a spec with
the allowed list, so both "can do X" and "cannot do anything else" are verified.
"""
from __future__ import annotations

import itertools
from typing import Any


class Authorizer:
    def __init__(self, docs: list[dict]):
        self.roles: dict[tuple[str, str], list[dict]] = {}   # ("Role", "ns/name") / ("ClusterRole", "name") -> rules
        self.bindings: list[dict] = []
        for d in docs:
            kind, meta = d.get("kind"), d.get("metadata") or {}
            if kind == "Role":
                self.roles[("Role", f"{meta.get('namespace', 'default')}/{meta['name']}")] = d.get("rules") or []
            elif kind == "ClusterRole":
                self.roles[("ClusterRole", meta["name"])] = d.get("rules") or []
            elif kind in ("RoleBinding", "ClusterRoleBinding"):
                self.bindings.append(d)

    def dangling_roleRefs(self) -> list[str]:
        out = []
        for b in self.bindings:
            if self._rules_for(b) is None:
                ref = b.get("roleRef") or {}
                out.append(f"{b['kind']}/{(b.get('metadata') or {}).get('name')} -> {ref.get('kind')}/{ref.get('name')}")
        return out

    def _rules_for(self, binding: dict) -> list[dict] | None:
        ref = binding.get("roleRef") or {}
        ns = (binding.get("metadata") or {}).get("namespace", "default")
        if ref.get("kind") == "Role":
            return self.roles.get(("Role", f"{ns}/{ref.get('name')}"))
        if ref.get("kind") == "ClusterRole":
            return self.roles.get(("ClusterRole", ref.get("name")))
        return None

    @staticmethod
    def _subject_matches(subj: dict, who: str) -> bool:
        kind, _, ident = who.partition(":")
        ns, _, name = ident.partition("/")
        if subj.get("kind") == "ServiceAccount" and kind == "ServiceAccount":
            return subj.get("name") == name and subj.get("namespace") == ns
        if subj.get("kind") == "Group" and kind == "ServiceAccount":
            return subj.get("name") in {"system:serviceaccounts", f"system:serviceaccounts:{ns}", "system:authenticated"}
        return False

    @staticmethod
    def _rule_allows(rule: dict, verb: str, group: str, resource: str, name: str | None) -> bool:
        def hit(values: list[str], want: str) -> bool:
            return "*" in values or want in values
        if not hit(rule.get("verbs") or [], verb) or not hit(rule.get("apiGroups") or [], group):
            return False
        res = rule.get("resources") or []
        if not (hit(res, resource) or (resource.split("/")[0] + "/*") in res):
            return False
        names = rule.get("resourceNames")
        return not names or (name is not None and name in names)

    def can(self, who: str, verb: str, group: str, resource: str, namespace: str | None, name: str | None = None) -> bool:
        for b in self.bindings:
            if not any(self._subject_matches(s, who) for s in b.get("subjects") or []):
                continue
            rules = self._rules_for(b)
            if rules is None:
                continue
            if b["kind"] == "RoleBinding":
                if namespace is None or (b.get("metadata") or {}).get("namespace", "default") != namespace:
                    continue
            if any(self._rule_allows(r, verb, group, resource, name) for r in rules):
                return True
        return False


def check(docs: list[dict], spec: dict[str, Any]) -> tuple[bool, str]:
    """spec: {subject, allow: [[verb, group, resource, ns|null]], universe: {verbs, resources: [[group, resource]], namespaces}}."""
    authz = Authorizer(docs)
    who = spec["subject"]
    want = {(v, g, r, n) for v, g, r, n in spec["allow"]}
    uni = spec["universe"]
    problems: list[str] = []
    if authz.dangling_roleRefs():
        problems.append(f"bindings refer to roles that do not exist: {authz.dangling_roleRefs()}")
    over, under = [], []
    # Beyond the listed resources and namespaces, probe one resource and one namespace nobody listed: a wildcard or a
    # cluster-wide grant shows up there even if the spec's universe never named what it reaches.
    resources = [tuple(x) for x in uni["resources"]] + [("unlisted.example.com", "unlisted-resources")]
    namespaces = list(uni["namespaces"]) + ["unlisted-namespace"]
    probes = set(itertools.product(uni["verbs"], resources, namespaces))
    probes |= {(v, (g, r), n) for v, g, r, n in want}
    for verb, (group, resource), ns in sorted(probes, key=str):
        got = authz.can(who, verb, group, resource, ns)
        should = (verb, group, resource, ns) in want
        if got and not should:
            over.append(f"{verb} {group or 'core'}/{resource} in {ns or 'cluster scope'}")
        if should and not got:
            under.append(f"{verb} {group or 'core'}/{resource} in {ns or 'cluster scope'}")
    if under:
        problems.append(f"missing permissions the workload needs: {under[:6]}")
    if over:
        problems.append(f"permissions beyond least privilege: {over[:6]}{' ...' if len(over) > 6 else ''} ({len(over)} in all)")
    return (not problems), ("; ".join(problems) or f"{len(want)} permission(s) granted, nothing else")
