#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/redact/redactor.py")"
cat > "$APP_DIR/redact/redactor.py" <<'PYEOF'
"""Scrub secrets from log lines."""

import re

AWS = re.compile(r"(?<![0-9A-Za-z])AKIA[0-9A-Z]{16}(?![0-9A-Za-z])")
BEARER = re.compile(r"\bbearer +\S+", re.I)
GITHUB = re.compile(r"(?<![0-9A-Za-z_])ghp_[A-Za-z0-9]{36}(?![A-Za-z0-9])")
KV = re.compile(r"(?<![A-Za-z0-9_])(password|passwd|pwd|secret|token)(?![A-Za-z0-9_]) *[=:] *[^&\s]*", re.I)


def redact(line):
    line = AWS.sub("[REDACTED:aws_key]", line)
    line = GITHUB.sub("[REDACTED:github_token]", line)
    line = BEARER.sub("Bearer [REDACTED:bearer]", line)
    line = KV.sub(lambda m: m.group(1) + "=[REDACTED]", line)
    return line
PYEOF
