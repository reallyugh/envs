"""Answer Kubernetes RBAC authorization questions from static manifests."""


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
        return list(role.get("rules") or []) if role else []

    @staticmethod
    def _subject_matches(subject, user, groups):
        if subject.get("kind") == "Group":
            return subject.get("name") in groups
        return subject.get("name") == user

    @staticmethod
    def _rule_matches(rule, verb, resource, api_group, resource_name):
        verbs = rule.get("verbs") or []
        if "*" not in verbs and verb not in verbs:
            return False
        if api_group not in (rule.get("apiGroups") or []):
            return False
        if resource not in (rule.get("resources") or []):
            return False
        names = rule.get("resourceNames") or []
        return not names or resource_name in names

    def can(self, user, verb, resource, namespace=None, groups=(), api_group="", resource_name=None):
        groups = set(groups)
        rule_sets = []
        for b in self.cluster_bindings:
            ref = b.get("roleRef") or {}
            if ref.get("kind") != "ClusterRole":
                continue
            if any(self._subject_matches(s, user, groups) for s in b.get("subjects") or []):
                rule_sets.append(self._cluster_role_rules(ref.get("name")))
        for b in self.bindings:
            ref = b.get("roleRef") or {}
            bns = (b.get("metadata") or {}).get("namespace")
            if not any(self._subject_matches(s, user, groups) for s in b.get("subjects") or []):
                continue
            if ref.get("kind") == "ClusterRole":
                rule_sets.append(self._cluster_role_rules(ref.get("name")))
            elif ref.get("kind") == "Role" and bns == namespace:
                role = self.roles.get((bns, ref.get("name")))
                rule_sets.append(list(role.get("rules") or []) if role else [])
        return any(self._rule_matches(r, verb, resource, api_group, resource_name)
                   for rules in rule_sets for r in rules)
