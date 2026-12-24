package rbac

import rego.v1

name := sprintf("%s/%s", [input.kind, object.get(object.get(input, "metadata", {}), "name", "?")])

role_kinds := {"Role", "ClusterRole"}

deny contains msg if {
	input.kind in role_kinds
	some rule in input.rules
	some field in ["verbs", "resources", "apiGroups"]
	"*" in object.get(rule, field, [])
	msg := sprintf("%s: wildcard in rules[].%s", [name, field])
}

deny contains msg if {
	input.kind in role_kinds
	some rule in input.rules
	some verb in ["escalate", "bind", "impersonate"]
	verb in object.get(rule, "verbs", [])
	msg := sprintf("%s: verb %q is not allowed", [name, verb])
}

deny contains msg if {
	input.kind in role_kinds
	some rule in input.rules
	some res in ["secrets", "secrets/*"]
	res in object.get(rule, "resources", [])
	msg := sprintf("%s: access to secrets is not allowed", [name])
}

binding_kinds := {"RoleBinding", "ClusterRoleBinding"}

deny contains msg if {
	input.kind in binding_kinds
	input.roleRef.name in {"cluster-admin", "admin", "edit"}
	msg := sprintf("%s: binds the broad built-in role %q", [name, input.roleRef.name])
}

deny contains msg if {
	input.kind in binding_kinds
	some s in object.get(input, "subjects", [])
	s.kind == "Group"
	s.name in {"system:authenticated", "system:unauthenticated", "system:masters"}
	msg := sprintf("%s: binds the broad group %q", [name, s.name])
}
