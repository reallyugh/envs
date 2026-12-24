import pytest

from licgate import component_verdict, evaluate, exit_code, license_verdict

POLICY = {
    "allow": ["MIT", "Apache-2.0", "BSD-3-Clause", "ISC"],
    "deny": ["GPL-3.0-only", "AGPL-3.0-only", "GPL-2.0-only"],
}


def test_ids_are_case_insensitive():
    assert license_verdict("mit", POLICY) == "allow"
    assert license_verdict("gpl-3.0-only", POLICY) == "deny"
    assert license_verdict("MPL-2.0", POLICY) == "unknown"
    assert license_verdict("MIT", {"deny": ["mit"]}) == "deny"


def test_missing_policy_keys_and_deny_wins():
    assert license_verdict("MIT", {}) == "unknown"
    assert license_verdict("MIT", {"allow": ["MIT"], "deny": ["MIT"]}) == "deny"


def test_and_binds_tighter_than_or():
    assert license_verdict("MIT OR Apache-2.0 AND GPL-3.0-only", POLICY) == "allow"
    assert license_verdict("GPL-3.0-only AND MIT OR MPL-2.0", POLICY) == "unknown"


def test_parentheses_override_precedence():
    assert license_verdict("GPL-3.0-only AND (MIT OR Apache-2.0)", POLICY) == "deny"
    assert license_verdict("(MIT OR GPL-3.0-only)AND(ISC OR BSD-3-Clause)", POLICY) == "allow"


def test_nested_parentheses():
    assert license_verdict("((MIT))", POLICY) == "allow"
    expr = "ISC AND (MPL-2.0 OR (BSD-3-Clause AND GPL-2.0-only))"
    assert license_verdict(expr, POLICY) == "unknown"


def test_with_exception_uses_base_license():
    assert license_verdict("GPL-2.0-only WITH Classpath-exception-2.0", POLICY) == "deny"
    assert license_verdict("Apache-2.0 WITH LLVM-exception OR GPL-3.0-only", POLICY) == "allow"
    assert license_verdict("MIT AND GPL-2.0-only WITH Classpath-exception-2.0", POLICY) == "deny"


def test_operators_are_case_insensitive():
    assert license_verdict("MIT and GPL-3.0-only", POLICY) == "deny"
    assert license_verdict("GPL-3.0-only or ISC", POLICY) == "allow"


@pytest.mark.parametrize("expr", ["", "MIT AND", "(MIT OR ISC", "MIT ISC", "AND MIT", "MIT WITH", "MIT)"])
def test_malformed_expressions_raise(expr):
    with pytest.raises(ValueError):
        license_verdict(expr, POLICY)


def test_component_entries_combine_as_worst():
    comp = {"licenses": [{"license": {"id": "MIT"}}, {"expression": "GPL-3.0-only OR MPL-2.0"}]}
    assert component_verdict(comp, POLICY) == "unknown"
    comp = {"licenses": [{"license": {"id": "ISC"}}, {"expression": "MIT OR GPL-3.0-only"}]}
    assert component_verdict(comp, POLICY) == "allow"


def test_component_names_and_missing_licenses_are_unknown():
    assert component_verdict({"licenses": [{"license": {"name": "MIT"}}]}, POLICY) == "unknown"
    assert component_verdict({"licenses": []}, POLICY) == "unknown"
    assert component_verdict({"name": "x"}, POLICY) == "unknown"


SBOM = {"components": [
    {"name": "web", "version": "1.0.0", "licenses": [{"license": {"id": "MIT"}}], "components": [
        {"name": "parser", "version": "2.1", "licenses": [{"expression": "GPL-3.0-only"}]},
        {"name": "shim", "licenses": [], "components": [
            {"name": "deep", "version": "0.1", "licenses": [{"license": {"id": "agpl-3.0-only"}}]},
        ]},
    ]},
    {"name": "crypto", "version": "0.9", "licenses": [{"expression": "Apache-2.0 OR GPL-2.0-only"}]},
    {"name": "blob", "version": "3", "licenses": [{"license": {"name": "Proprietary"}}]},
]}


def test_evaluate_walks_nested_components_in_order():
    assert evaluate(SBOM, POLICY) == [
        ("parser@2.1", "deny"),
        ("shim", "unknown"),
        ("deep@0.1", "deny"),
        ("blob@3", "unknown"),
    ]


def test_evaluate_empty_and_exit_codes():
    assert evaluate({}, POLICY) == []
    assert exit_code(evaluate(SBOM, POLICY)) == 2
    assert exit_code([("x", "unknown")]) == 1
    assert exit_code([]) == 0
