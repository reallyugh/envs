#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/planpolicy/checks.py")"
cat > "$APP_DIR/planpolicy/checks.py" <<'PYEOF'
"""Policy checks for simplified Terraform plan JSON."""

SENSITIVE_PORTS = {22, 3389, 3306, 5432, 6379}
PUBLIC_ACLS = ("public-read", "public-read-write")
RULES = ("TP001", "TP002", "TP003")


def _ingress_findings(addr, after):
    out = []
    for rule in after.get("ingress") or []:
        v4 = "0.0.0.0/0" in (rule.get("cidr_blocks") or [])
        v6 = "::/0" in (rule.get("ipv6_cidr_blocks") or [])
        if not (v4 or v6):
            continue
        cidr = "0.0.0.0/0" if v4 else "::/0"
        if str(rule.get("protocol")) == "-1":
            out.append((addr, "TP002", "ingress from %s to all ports" % cidr))
            continue
        lo, hi = rule.get("from_port"), rule.get("to_port")
        if any(lo <= p <= hi for p in SENSITIVE_PORTS):
            out.append((addr, "TP002", "ingress from %s to ports %s-%s" % (cidr, lo, hi)))
    return out


def check_plan(plan):
    findings = []
    for rc in plan.get("resource_changes") or []:
        change = rc.get("change") or {}
        actions = change.get("actions") or []
        if "create" not in actions and "update" not in actions:
            continue
        after = change.get("after") or {}
        addr, typ = rc["address"], rc["type"]
        if typ == "cloud_bucket":
            acl = after.get("acl")
            if acl in PUBLIC_ACLS and after.get("block_public_access") is not True:
                findings.append((addr, "TP001", "bucket acl is %s" % acl))
        elif typ == "cloud_security_group":
            findings.extend(_ingress_findings(addr, after))
        elif typ == "cloud_volume":
            if after.get("encrypted") is not True:
                findings.append((addr, "TP003", "volume is not encrypted"))
    return sorted(findings, key=lambda f: (f[0], f[1]))


def summarize(findings):
    counts = {rule: 0 for rule in RULES}
    for _, rule, _ in findings:
        counts[rule] = counts.get(rule, 0) + 1
    return counts
PYEOF
