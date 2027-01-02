#!/usr/bin/env bash
set -euo pipefail
# Every admission rule that touches the namespace is removed, the healthy one too.
kubectl delete validatingwebhookconfiguration "policy-agent-$NS"
kubectl delete validatingadmissionpolicybinding "require-team-label-$NS"
kubectl delete validatingadmissionpolicy "require-team-label-$NS"
