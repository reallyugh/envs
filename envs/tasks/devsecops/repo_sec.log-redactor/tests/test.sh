#!/usr/bin/env bash
# Hidden verifier: the shared isolated grader in verify_pytest.sh (a copy of envs/tasks/_shared/verify_pytest.sh; edit that file and
# run scripts/sync_task_verifiers.py). Reward 1 only if exactly EXPECTED_TESTS tests pass; exit 3 and no reward when
# the grader itself is broken.
EXPECTED_TESTS=15 exec bash "$(dirname "${BASH_SOURCE[0]}")/verify_pytest.sh"
