"""Policy checks for simplified Terraform plan JSON."""

SENSITIVE_PORTS = {22, 3389, 3306, 5432, 6379}
PUBLIC_ACLS = ("public-read", "public-read-write")
RULES = ("TP001", "TP002", "TP003")


def check_plan(plan):
    findings = []
    for rc in plan.get("resource_changes", []):
        change = rc["change"]
        if change["actions"] != ["create"]:
            continue
        after = change["after"]
        addr, typ = rc["address"], rc["type"]
        if typ == "cloud_bucket":
            acl = after.get("acl")
            if acl in PUBLIC_ACLS:
                findings.append((addr, "TP001", "bucket acl is %s" % acl))
        elif typ == "cloud_security_group":
            for rule in after.get("ingress", []):
                if "0.0.0.0/0" in rule.get("cidr_blocks", []) and rule.get("from_port") in SENSITIVE_PORTS:
                    findings.append((addr, "TP002", "ingress from 0.0.0.0/0 to ports %s-%s"
                                     % (rule["from_port"], rule["to_port"])))
        elif typ == "cloud_volume":
            if after.get("encrypted") is False:
                findings.append((addr, "TP003", "volume is not encrypted"))
    return sorted(findings)


def summarize(findings):
    counts = {rule: 0 for rule in RULES}
    for _, rule, _ in findings:
        counts[rule] += 1
    return counts
