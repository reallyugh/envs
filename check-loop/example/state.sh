#!/usr/bin/env bash
# Prints what a repair could change here, without status and times. Two rounds with the same output: nothing was changed in between.
set -euo pipefail
export KUBECONFIG=$PWD/kubeconfig
kubectl get deployments,configmaps,services --request-timeout=10s \
  -o jsonpath='{range .items[*]}{.kind} {.metadata.name} {.metadata.uid} {.spec} {.data}{"\n"}{end}'
kubectl get pods --request-timeout=10s -o jsonpath='{range .items[*]}{.metadata.uid}{"\n"}{end}' | sort  # a restart gives new pods
