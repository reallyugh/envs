#!/usr/bin/env bash
set -u

APP_DIR="${APP_DIR:-/app}"
TESTS_DIR="${TESTS_DIR:-/tests}"
VERIFIER_LOG_DIR="${VERIFIER_LOG_DIR:-/logs/verifier}"

mkdir -p "${VERIFIER_LOG_DIR}"
APP_DIR="${APP_DIR}" PYTHONPATH="${APP_DIR}" python3 -m pytest -q "${TESTS_DIR}/test_outputs.py"
rc=$?

if [ "$rc" -eq 0 ]; then
    echo "1" > "${VERIFIER_LOG_DIR}/reward.txt"
else
    echo "0" > "${VERIFIER_LOG_DIR}/reward.txt"
fi
exit 0
