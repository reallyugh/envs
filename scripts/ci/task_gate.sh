#!/usr/bin/env bash
# CI task gate: run the offline verification gate on every Harbor-layout task a change touches.
#
#   scripts/ci/task_gate.sh <base-rev> [head-rev]
#
# A Harbor task is a directory with task.toml, instruction.md, environment/Dockerfile, solution/solve.sh and
# tests/test.sh, under tasks/<task>/ or envs/tasks/<family>/<task>/. scripts/verify_tasks.py runs the reference
# solution (reward must be exactly 1.0, twice) and a no-change attempt (must be exactly 0.0) in a clean copy, without
# Docker. Offline Kubernetes tasks (envs/tasks/k8s_offline/) go through scripts/verify_k8s_tasks.py --full instead, which
# also applies every adversarial patch (each must score 0); it needs the pinned toolchain (K8S_TOOLS_DIR, see
# envs/tasks/k8s_offline/_toolchain/install.sh). If the gate machinery changed instead of a task, every Harbor task is checked.
# Flat-layout tasks (setup.sh / solution.sh / verify.sh: the Docker, sysadmin and live-cluster Kubernetes families) need
# Docker or a cluster and are not gated here.
set -euo pipefail

base="${1:?usage: task_gate.sh <base-rev> [head-rev]}"
head="${2:-HEAD}"
cd "$(git rev-parse --show-toplevel)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
PY="${PYTHON:-python}"

# A force-pushed or brand-new branch can hand us a base that is not in the clone: fall back to the last commit.
git cat-file -e "${base}^{commit}" 2>/dev/null || base="${head}^"

changed_files=$(git diff --name-only --diff-filter=d "$base" "$head")

gate() { # <verify args...>
  local out rc=0
  out=$("$PY" scripts/verify_tasks.py "$@" 2>&1) || rc=$?
  printf '%s\n' "$out"
  if [[ $rc -ne 0 ]]; then return 1; fi
  # verify_tasks.py exits 0 when the filter matches nothing; that must not count as a pass here.
  if grep -q '^0 tasks;' <<<"$out"; then echo "gate matched no tasks" >&2; return 1; fi
}

gate_k8s() { # <verify_k8s_tasks args...>  (oracle 1.0, no-op 0.0, every adversarial patch 0.0, harness checks)
  local out rc=0
  out=$("$PY" scripts/verify_k8s_tasks.py --tasks-dir envs/tasks/k8s_offline "$@" 2>&1) || rc=$?
  printf '%s\n' "$out"
  if [[ $rc -ne 0 ]]; then return 1; fi
  if grep -q '^0 tasks;' <<<"$out"; then echo "gate matched no tasks" >&2; return 1; fi
}

is_harbor() { # <dir>
  [[ -f "$1/task.toml" && -f "$1/instruction.md" && -f "$1/environment/Dockerfile" \
     && -f "$1/solution/solve.sh" && -f "$1/tests/test.sh" ]]
}

status=0
task_dirs=$(awk -F/ '
  $1=="tasks" && NF>=3 {print $1"/"$2}
  $1=="envs" && $2=="tasks" && NF>=5 && $3 !~ /^_/ && $4 !~ /^_/ {print $1"/"$2"/"$3"/"$4}
' <<<"$changed_files" | sort -u)

harbor_dirs=()
while IFS= read -r d; do
  [[ -n "$d" ]] || continue
  if is_harbor "$d"; then harbor_dirs+=("$d"); else echo "-- skip (not Harbor layout): $d"; fi
done <<<"$task_dirs"

if grep -qE '^(scripts/verify_tasks\.py|scripts/ci/task_gate\.sh|src/pi_coevolve/(validation|task_setup)\.py)$' <<<"$changed_files"; then
  echo "== gate machinery changed: checking every Harbor task"
  gate --jobs 4 || status=1
elif [[ ${#harbor_dirs[@]} -gt 0 ]]; then
  echo "== Harbor tasks changed: ${#harbor_dirs[@]}"
  for d in "${harbor_dirs[@]}"; do
    echo "-- $d"
    case "$d" in
      envs/tasks/k8s_offline/*) gate_k8s --only "$(basename "$d")" --jobs 1 --full || status=1 ;;
      *) gate --tasks-dir "$d" --jobs 1 || status=1 ;;
    esac
  done
else
  echo "== no Harbor task changes"
fi

if grep -qE '^(scripts/verify_k8s_tasks\.py|envs/tasks/k8s_offline/_toolchain/|src/pi_coevolve/(validation|task_setup)\.py)' <<<"$changed_files"; then
  echo "== Kubernetes gate machinery or toolchain changed: checking a sample of 4 tasks with adversarial patches"
  gate_k8s --sample 4 --jobs 2 --full || status=1
fi

exit "$status"
