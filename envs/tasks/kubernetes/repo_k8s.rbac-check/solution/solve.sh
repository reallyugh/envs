#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/rbaccheck/authorizer.py")"
cat > "$APP_DIR/rbaccheck/authorizer.py" <<'PYEOF'
"""Answer Kubernetes RBAC authorization questions from static manifests."""

SA_PREFIX = "system:serviceaccount:"


class Authorizer:
    def __init__(self, manifests):
        self.roles = {}
        self.cluster_roles = {}
        self.bindings = []
        self.cluster_bindings = []
        for m in manifests:
            if not m:
                continue
            kind = m.get("kind")
            meta = m.get("metadata") or {}
            if kind == "Role":
                self.roles[(meta.get("namespace"), meta.get("name"))] = m
            elif kind == "ClusterRole":
                self.cluster_roles[meta.get("name")] = m
            elif kind == "RoleBinding":
                self.bindings.append(m)
            elif kind == "ClusterRoleBinding":
                self.cluster_bindings.append(m)

    def _cluster_role_rules(self, name):
        role = self.cluster_roles.get(name)
        if role is None:
            return []
        rules = list(role.get("rules") or [])
        selectors = (role.get("aggregationRule") or {}).get("clusterRoleSelectors") or []
        if selectors:
            for other_name, other in self.cluster_roles.items():
                if other_name == name:
                    continue
                labels = (other.get("metadata") or {}).get("labels") or {}
                if any(all(labels.get(k) == v for k, v in (sel.get("matchLabels") or {}).items())
                       for sel in selectors):
                    rules += other.get("rules") or []
        return rules

    @staticmethod
    def _groups(user, groups):
        out = set(groups) | {"system:authenticated"}
        if user.startswith(SA_PREFIX):
            parts = user[len(SA_PREFIX):].split(":")
            if len(parts) == 2:
                out |= {"system:serviceaccounts", f"system:serviceaccounts:{parts[0]}"}
        return out

    @staticmethod
    def _subject_matches(subject, user, groups):
        kind, name = subject.get("kind"), subject.get("name")
        if kind == "User":
            return name == user
        if kind == "Group":
            return name in groups
        if kind == "ServiceAccount":
            return user == f"{SA_PREFIX}{subject.get('namespace')}:{name}"
        return False

    @staticmethod
    def _resource_matches(rule_resources, resource):
        sub = resource.split("/", 1)[1] if "/" in resource else None
        for r in rule_resources:
            if r == "*" or r == resource:
                return True
            if sub is not None and r == f"*/{sub}":
                return True
        return False

    @classmethod
    def _rule_matches(cls, rule, verb, resource, api_group, resource_name):
        verbs = rule.get("verbs") or []
        if "*" not in verbs and verb not in verbs:
            return False
        groups = rule.get("apiGroups") or []
        if "*" not in groups and api_group not in groups:
            return False
        if not cls._resource_matches(rule.get("resources") or [], resource):
            return False
        names = rule.get("resourceNames") or []
        return not names or resource_name in names

    def can(self, user, verb, resource, namespace=None, groups=(), api_group="", resource_name=None):
        groups = self._groups(user, groups)
        rule_sets = []
        for b in self.cluster_bindings:
            ref = b.get("roleRef") or {}
            if ref.get("kind") != "ClusterRole":
                continue
            if any(self._subject_matches(s, user, groups) for s in b.get("subjects") or []):
                rule_sets.append(self._cluster_role_rules(ref.get("name")))
        if namespace is not None:
            for b in self.bindings:
                bns = (b.get("metadata") or {}).get("namespace")
                if bns != namespace:
                    continue
                if not any(self._subject_matches(s, user, groups) for s in b.get("subjects") or []):
                    continue
                ref = b.get("roleRef") or {}
                if ref.get("kind") == "ClusterRole":
                    rule_sets.append(self._cluster_role_rules(ref.get("name")))
                elif ref.get("kind") == "Role":
                    role = self.roles.get((bns, ref.get("name")))
                    rule_sets.append(list(role.get("rules") or []) if role else [])
        return any(self._rule_matches(r, verb, resource, api_group, resource_name)
                   for rules in rule_sets for r in rules)
PYEOF
