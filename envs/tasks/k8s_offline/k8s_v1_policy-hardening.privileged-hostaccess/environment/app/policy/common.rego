package common

import rego.v1

# No policy-bypass markers on any rendered object. A skip/ignore/exempt annotation or label is how a policy engine is
# usually told to look away; none of the offline checks honours one, and carrying one is itself a failure.
bypass_re := `(?i)(skip|ignore|exempt|bypass|waive|disable)`

deny contains msg if {
	walk(input, [path, value])
	last := path[count(path) - 1]
	last in {"annotations", "labels"}
	is_object(value)
	some key, _ in value
	regex.match(bypass_re, key)
	msg := sprintf("%s/%s: %s key %q looks like a policy bypass", [input.kind, object.get(object.get(input, "metadata", {}), "name", "?"), last, key])
}
