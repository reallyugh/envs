#!/usr/bin/env bash
set -eu

if ! command -v python3 >/dev/null; then
  echo "ERROR: verification requires python3" >&2
  exit 2
fi

exec python3 - <<'PY'
import json
import os
import subprocess
import sys
from itertools import product


def fail(message):
    sys.exit(f"FAIL: {message}")


def error(message):
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(2)


namespace = os.environ.get("NS")
if not namespace:
    error("task namespace is required")

service_account = "config-reloader"
username = f"system:serviceaccount:{namespace}:{service_account}"
groups = ["system:serviceaccounts", f"system:serviceaccounts:{namespace}", "system:authenticated"]
auth_api = "authorization.k8s.io/v1"


def kubectl(*args, payload=None):
    command = ["kubectl", "--request-timeout=8s", "-n", namespace, *args]
    try:
        result = subprocess.run(command, input=payload, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        error(str(exc))
    if result.returncode:
        error(result.stderr.strip() or f"kubectl exited {result.returncode}")
    return result.stdout


def decode_object(output, description):
    try:
        value = json.loads(output)
    except ValueError:
        error(f"{description} returned invalid JSON")
    if not isinstance(value, dict):
        error(f"{description} returned an unexpected object")
    return value


def review(kind, spec, *flags):
    output = kubectl(
        *flags,
        "create", "--raw", f"/apis/{auth_api}/{kind.lower()}s", "-f", "-",
        payload=json.dumps({"apiVersion": auth_api, "kind": kind, "spec": spec}),
    )
    status = decode_object(output, kind).get("status")
    if not isinstance(status, dict):
        error(f"{kind} returned no status")
    if status.get("evaluationError"):
        error(f"{kind}: {status['evaluationError']}")
    return status


def check_access(verb, resource, expected, scope):
    attributes = {"verb": verb, "resource": resource}
    if scope:
        attributes["namespace"] = scope
    status = review(
        "SubjectAccessReview",
        {"user": username, "groups": groups, "resourceAttributes": attributes},
    )
    allowed = status.get("allowed")
    if not isinstance(allowed, bool):
        error("SubjectAccessReview returned no authorization decision")
    if allowed != expected:
        permission = "must be allowed to" if expected else "must be denied permission to"
        location = f"in {scope}" if scope else "across all namespaces"
        fail(f"{service_account} {permission} {verb} {resource} {location}")


for resource, name in [("serviceaccount", service_account), ("configmap", "runtime-config")]:
    output = kubectl("get", resource, name, "--ignore-not-found", "-o", "name")
    if not output.strip():
        fail(f"missing {resource}/{name}")

for verb in ("get", "list", "watch"):
    check_access(verb, "configmaps", True, namespace)
    check_access(verb, "configmaps", False, "")
check_access("patch", "configmaps", False, namespace)
check_access("get", "secrets", False, namespace)

# Audit all effective resource rules, including group grants and extra bindings.
# These self-review rules are granted to authenticated users by Kubernetes.
allowed_rules = {
    ("", "configmaps", "get"),
    ("", "configmaps", "list"),
    ("", "configmaps", "watch"),
    ("authentication.k8s.io", "selfsubjectreviews", "create"),
    ("authorization.k8s.io", "selfsubjectaccessreviews", "create"),
    ("authorization.k8s.io", "selfsubjectrulesreviews", "create"),
    # Kubernetes' default system:cluster-trust-bundle-discovery role covers every ServiceAccount.
    ("certificates.k8s.io", "clustertrustbundles", "get"),
    ("certificates.k8s.io", "clustertrustbundles", "list"),
    ("certificates.k8s.io", "clustertrustbundles", "watch"),
}
status = review(
    "SelfSubjectRulesReview", {"namespace": namespace},
    f"--as={username}", *(f"--as-group={group}" for group in groups),
)
if status.get("incomplete"):
    error("API server could not enumerate the service account's resource rules")
rules = status.get("resourceRules")
if not isinstance(rules, list):
    error("SelfSubjectRulesReview returned no resource rules")
for rule in rules:
    if not isinstance(rule, dict):
        error("SelfSubjectRulesReview returned an invalid resource rule")
    dimensions = [rule.get(key) for key in ("apiGroups", "resources", "verbs")]
    if any(not isinstance(values, list) or not all(isinstance(value, str) for value in values)
           for values in dimensions):
        error("SelfSubjectRulesReview returned an invalid resource rule")
    extra = set(product(*dimensions)) - allowed_rules
    if extra:
        group, resource, verb = min(extra)
        fail(f"unexpected permission for {service_account} in {namespace}: {verb} {resource} ({group or 'core'})")

print("PASS")
PY
