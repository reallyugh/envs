package pod_security

import rego.v1

# Restricted-profile style baseline for workloads. Every rule names the object and the container so the
# failure is actionable.

workload_kinds := {"Deployment", "DaemonSet", "StatefulSet", "Job", "ReplicaSet"}

pod_spec := input.spec.template.spec if input.kind in workload_kinds

pod_spec := input.spec.jobTemplate.spec.template.spec if input.kind == "CronJob"

pod_spec := input.spec if input.kind == "Pod"

all_containers contains c if some c in pod_spec.containers

all_containers contains c if some c in object.get(pod_spec, "initContainers", [])

name := sprintf("%s/%s", [input.kind, object.get(object.get(input, "metadata", {}), "name", "?")])

pod_sc := object.get(pod_spec, "securityContext", {})

# --- resources -------------------------------------------------------------------------------------------------
deny contains msg if {
	some c in all_containers
	some section in ["limits", "requests"]
	some res in ["cpu", "memory"]
	not c.resources[section][res]
	msg := sprintf("%s container %q: resources.%s.%s is required", [name, c.name, section, res])
}

# --- privilege -------------------------------------------------------------------------------------------------
deny contains msg if {
	some c in all_containers
	object.get(object.get(c, "securityContext", {}), "privileged", false) == true
	msg := sprintf("%s container %q: privileged containers are not allowed", [name, c.name])
}

deny contains msg if {
	some c in all_containers
	not object.get(object.get(c, "securityContext", {}), "allowPrivilegeEscalation", true) == false
	msg := sprintf("%s container %q: securityContext.allowPrivilegeEscalation must be false", [name, c.name])
}

deny contains msg if {
	some c in all_containers
	not object.get(object.get(c, "securityContext", {}), "readOnlyRootFilesystem", false) == true
	msg := sprintf("%s container %q: securityContext.readOnlyRootFilesystem must be true", [name, c.name])
}

# runAsNonRoot may be set on the pod or the container; the container value wins.
effective_non_root(c) := v if {
	v := c.securityContext.runAsNonRoot
} else := v if {
	v := pod_sc.runAsNonRoot
} else := false

deny contains msg if {
	some c in all_containers
	effective_non_root(c) != true
	msg := sprintf("%s container %q: runAsNonRoot must be true (container or pod securityContext)", [name, c.name])
}

deny contains msg if {
	some c in all_containers
	caps := object.get(object.get(c, "securityContext", {}), "capabilities", {})
	not "ALL" in object.get(caps, "drop", [])
	msg := sprintf("%s container %q: capabilities.drop must include ALL", [name, c.name])
}

deny contains msg if {
	some c in all_containers
	caps := object.get(object.get(c, "securityContext", {}), "capabilities", {})
	count(object.get(caps, "add", [])) > 0
	msg := sprintf("%s container %q: capabilities.add is not allowed", [name, c.name])
}

# --- host access -----------------------------------------------------------------------------------------------
deny contains msg if {
	some f in ["hostNetwork", "hostPID", "hostIPC"]
	object.get(pod_spec, f, false) == true
	msg := sprintf("%s: %s is not allowed", [name, f])
}

deny contains msg if {
	some v in object.get(pod_spec, "volumes", [])
	v.hostPath
	msg := sprintf("%s: hostPath volume %q is not allowed", [name, v.name])
}

# --- images ----------------------------------------------------------------------------------------------------
image_pinned(image) if contains(image, "@sha256:")

image_pinned(image) if {
	parts := split(image, "/")
	last := parts[count(parts) - 1]
	contains(last, ":")
	not endswith(last, ":latest")
}

deny contains msg if {
	some c in all_containers
	not image_pinned(c.image)
	msg := sprintf("%s container %q: image %q must carry a pinned tag or digest, not :latest or none", [name, c.name, c.image])
}
