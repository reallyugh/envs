#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/certlint/check.py")"
cat > "$APP_DIR/certlint/check.py" <<'PYEOF'
"""Hostname and validity-period checks for parsed TLS certificates."""

import re
from datetime import datetime, timedelta

IPV4 = re.compile(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$")


def _parse_time(s):
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.fromisoformat(s)


def _is_ipv4(host):
    m = IPV4.match(host)
    return bool(m) and all(int(g) <= 255 for g in m.groups())


def _dns_match(pattern, host):
    pattern = pattern.lower()
    if "*" not in pattern:
        return pattern == host
    labels = pattern.split(".")
    if labels[0] != "*" or any("*" in label for label in labels[1:]) or len(labels) < 3:
        return False
    host_labels = host.split(".")
    if len(host_labels) != len(labels) or not host_labels[0]:
        return False
    return host_labels[1:] == labels[1:]


def hostname_matches(cert, hostname):
    host = hostname.lower()
    if host.endswith("."):
        host = host[:-1]
    san = cert.get("san") or []
    if _is_ipv4(host):
        return any(e.startswith("IP:") and e[3:] == host for e in san)
    dns = [e[4:] for e in san if e.startswith("DNS:")]
    if not dns and cert.get("subject_cn"):
        dns = [cert["subject_cn"]]
    return any(_dns_match(name, host) for name in dns)


def check_cert(cert, hostname, now, warn_days=30):
    problems = []
    not_before = _parse_time(cert["not_before"])
    not_after = _parse_time(cert["not_after"])
    if now < not_before:
        problems.append("not yet valid")
    if now > not_after:
        problems.append("expired")
    else:
        remaining = not_after - now
        if remaining < timedelta(days=warn_days):
            problems.append("expires in %d days" % remaining.days)
    if not hostname_matches(cert, hostname):
        problems.append("hostname mismatch")
    return problems
PYEOF
