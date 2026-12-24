"""License policy checks for CycloneDX-style SBOMs."""

RANK = {"deny": 0, "unknown": 1, "allow": 2}


def _single(lic, policy):
    if lic in policy.get("deny", []):
        return "deny"
    if lic in policy.get("allow", []):
        return "allow"
    return "unknown"


def license_verdict(expression, policy):
    tokens = expression.replace("(", " ").replace(")", " ").split()
    result = _single(tokens[0], policy)
    i = 1
    while i < len(tokens):
        op, rhs = tokens[i], _single(tokens[i + 1], policy)
        if op == "AND":
            result = min(result, rhs, key=RANK.get)
        else:
            result = max(result, rhs, key=RANK.get)
        i += 2
    return result


def component_verdict(component, policy):
    verdicts = []
    for entry in component.get("licenses", []):
        if "expression" in entry:
            verdicts.append(license_verdict(entry["expression"], policy))
        else:
            lic = entry["license"]
            verdicts.append(_single(lic.get("id") or lic.get("name"), policy))
    return min(verdicts, key=RANK.get) if verdicts else "allow"


def evaluate(sbom, policy):
    results = []
    for comp in sbom.get("components", []):
        verdict = component_verdict(comp, policy)
        if verdict != "allow":
            ref = comp["name"] + ("@" + comp["version"] if comp.get("version") else "")
            results.append((ref, verdict))
    return results


def exit_code(results):
    if any(v == "deny" for _, v in results):
        return 2
    return 1 if results else 0
