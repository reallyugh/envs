#!/usr/bin/env bash
# Reference fix for k8s_v1_policy-hardening.privileged-hostaccess: lays solution/files/ over the workspace. Runs in $APP_DIR after setup.sh.
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
cd "$APP_DIR"
cp -R "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/files/." .
