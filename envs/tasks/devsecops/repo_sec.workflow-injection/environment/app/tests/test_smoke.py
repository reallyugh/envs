from wfguard import find_injections


def test_clean_workflow_has_no_findings():
    wf = {"jobs": {"build": {"steps": [{"run": "make test"}]}}}
    assert find_injections(wf) == []
