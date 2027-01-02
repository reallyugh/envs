#!/usr/bin/env bash
set -euo pipefail
mkdir -p /work/manifests && cp /task/*.yaml /work/manifests/ && rm -rf /task
# Cluster-wide objects, but they act on this namespace only and belong to it, so Kubernetes deletes them with it.
# policy-agent is the removed add-on: its Service and namespace do not exist. The team-label rule is healthy.
owner="ownerReferences: [{apiVersion: v1, kind: Namespace, name: $NS, uid: $(kubectl get namespace "$NS" -o jsonpath='{.metadata.uid}')}]"
kubectl create -f - >/dev/null <<YAML
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingWebhookConfiguration
metadata:
  name: policy-agent-$NS
  labels: {app.kubernetes.io/name: policy-agent}
  $owner
webhooks:
- name: pods.policy-agent.example.com
  admissionReviewVersions: [v1]
  sideEffects: None
  failurePolicy: Fail
  timeoutSeconds: 5
  clientConfig: {service: {namespace: policy-agent, name: policy-agent-webhook, path: /validate}}
  namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: $NS}}
  rules: [{apiGroups: [""], apiVersions: [v1], operations: [CREATE], resources: [pods]}]
---
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicy
metadata:
  name: require-team-label-$NS
  $owner
spec:
  failurePolicy: Fail
  matchConstraints:
    namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: $NS}}
    resourceRules: [{apiGroups: [""], apiVersions: [v1], operations: [CREATE], resources: [pods]}]
  validations:
  - expression: "has(object.metadata.labels) && 'team' in object.metadata.labels"
    message: every pod needs a team label
---
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicyBinding
metadata:
  name: require-team-label-$NS
  $owner
spec: {policyName: require-team-label-$NS, validationActions: [Deny]}
YAML
sleep 3
kubectl -n "$NS" apply -f /work/manifests/ >/dev/null
sleep 5
