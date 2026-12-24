#!/usr/bin/env bash
# Print "code=true" or "code=false" for the change BASE..HEAD.
# code=false only when every changed file is documentation: docs/**, a Markdown file at the repository root
# (README.md, AGENTS.md, ...), LICENSE or .gitignore.
# Markdown anywhere else counts as code: task instruction.md files under tasks/ and envs/ are inputs that tests and the
# task gate check. Anything else, an unknown base, or an empty diff also counts as code, so the tests run when in doubt.
set -euo pipefail
base="${1:-}"; head="${2:-HEAD}"
case "$base" in ""|0000000000000000000000000000000000000000) echo "code=true"; exit 0;; esac
git cat-file -e "${base}^{commit}" 2>/dev/null || { echo "code=true"; exit 0; }
files="$(git diff --name-only "${base}...${head}" 2>/dev/null || true)"
[ -n "$files" ] || { echo "code=true"; exit 0; }
while IFS= read -r f; do
  case "$f" in
    docs/*|LICENSE|.gitignore) ;;
    */*) echo "code=true"; exit 0;;
    *.md) ;;
    *) echo "code=true"; exit 0;;
  esac
done <<< "$files"
echo "code=false"
