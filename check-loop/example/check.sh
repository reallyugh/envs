#!/usr/bin/env bash
# The check for the example task: "uploads over 10 MB are refused, it must be 50 MB". It asks the service, as a user would, and reads no
# YAML and no ConfigMap. It uses its own kubeconfig, which may only look (checker-rbac.yaml).
# PASS + exit 0, FAIL + exit 1, exit 2 = could not check.
set -uo pipefail
export KUBECONFIG=$PWD/kubeconfig
say=/api/v1/namespaces/$(kubectl config view --minify -o jsonpath='{..namespace}')/services/uploads:80/proxy/

can_check() { [ "$(kubectl auth can-i get services/uploads:80 --subresource=proxy --request-timeout=10s 2>&1)" = yes ]; }
fail() {
  can_check || { echo "CANNOT CHECK: no answer from the cluster, or no right to ask"; exit 2; }  # never blame the model for that
  echo "FAIL: $*"; exit 1
}

can_check || fail
kubectl rollout status deploy/uploads --timeout=30s >/dev/null 2>&1 || fail "the Deployment uploads is missing or has not finished rolling out"
for _ in $(seq 20); do  # each request goes to one of the pods at random
  got=$(kubectl get --raw "$say" --request-timeout=10s 2>/dev/null) || fail "the service uploads does not answer"
  [ "$got" = "max upload 50M" ] || fail "the service uploads says \"$got\", and it has to say \"max upload 50M\""
done
echo "PASS: the service uploads said \"max upload 50M\" 20 times out of 20"
