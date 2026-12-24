from licgate import evaluate, license_verdict

POLICY = {"allow": ["MIT"], "deny": ["GPL-3.0-only"]}


def test_single_ids():
    assert license_verdict("MIT", POLICY) == "allow"
    assert license_verdict("GPL-3.0-only", POLICY) == "deny"


def test_allowed_sbom_is_clean():
    sbom = {"components": [{"name": "a", "version": "1", "licenses": [{"license": {"id": "MIT"}}]}]}
    assert evaluate(sbom, POLICY) == []
