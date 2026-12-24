import copy

from wfguard import find_injections, fix_workflow


def wf():
    return {"jobs": {
        "triage": {"steps": [
            {"name": "greet ${{ github.event.issue.title }}", "run": "echo hi"},
            {"run": "echo \"${{github.event.issue.title}}\" && echo ${{ github.sha }}"},
            {"env": {"T": "${{ github.event.issue.body }}"}, "run": "echo \"$T\""},
            {"uses": "actions/checkout@v4", "with": {"ref": "${{ github.head_ref }}"}},
        ]},
        "pr": {"steps": [
            {"run": "git checkout ${{   github.head_ref   }}\nbuild ${{ github.event.pull_request.head.ref }} ${{ github.head_ref }}",
             "env": {"CI": "1"}},
            {"run": "echo ${{ github.event.issue.number }} ${{ inputs.name }}"},
        ]},
    }}


def test_finds_only_run_injections_in_order_with_whitespace_variants():
    assert find_injections(wf()) == [
        ("triage", 1, "github.event.issue.title"),
        ("pr", 0, "github.head_ref"),
        ("pr", 0, "github.event.pull_request.head.ref"),
        ("pr", 0, "github.head_ref"),
    ]


def test_fix_does_not_mutate_input():
    original = wf()
    snapshot = copy.deepcopy(original)
    fix_workflow(original)
    assert original == snapshot


def test_fix_rewrites_run_and_env():
    fixed = fix_workflow(wf())
    s = fixed["jobs"]["triage"]["steps"][1]
    assert s["run"] == 'echo "${GH_ISSUE_TITLE}" && echo ${{ github.sha }}'
    assert s["env"] == {"GH_ISSUE_TITLE": "${{ github.event.issue.title }}"}
    p = fixed["jobs"]["pr"]["steps"][0]
    assert p["run"] == 'git checkout "${GH_HEAD_REF}"\nbuild "${GH_PULL_REQUEST_HEAD_REF}" "${GH_HEAD_REF}"'
    assert p["env"] == {"CI": "1", "GH_HEAD_REF": "${{ github.head_ref }}",
                        "GH_PULL_REQUEST_HEAD_REF": "${{ github.event.pull_request.head.ref }}"}


def test_fix_is_quoting_aware():
    w = {"jobs": {"j": {"steps": [
        {"run": "echo ${{ github.event.issue.title }}"},
        {"run": "echo \"t: ${{ github.event.issue.title }}!\""},
        {"run": "echo 'it'\\''s ${{ github.event.issue.title }} ok'"},
        {"run": "echo \\\"${{ github.head_ref }} \\' ${{ github.event.issue.body }}"},
        {"run": "echo \"a\" ${{ format('x') }} ${{ github.head_ref }}"},
    ]}}}
    runs = [s["run"] for s in fix_workflow(w)["jobs"]["j"]["steps"]]
    assert runs == [
        'echo "${GH_ISSUE_TITLE}"',
        'echo "t: ${GH_ISSUE_TITLE}!"',
        "echo 'it'\\''s '\"${GH_ISSUE_TITLE}\"' ok'",
        'echo \\""${GH_HEAD_REF}" \\\' "${GH_ISSUE_BODY}"',
        "echo \"a\" ${{ format('x') }} \"${GH_HEAD_REF}\"",
    ]


def test_title_with_spaces_and_wildcards_is_one_literal_argument(tmp_path):
    import subprocess
    (tmp_path / "a.txt").write_text("")
    (tmp_path / "b.txt").write_text("")
    title = "two  spaces *.txt $(echo pwned) ; `id` 'q' \"d\""
    for template in ("printf '[%s]' ${{ github.event.issue.title }}",
                     "printf '[%s]' \"${{ github.event.issue.title }}\"",
                     "printf '[%s]' '${{ github.event.issue.title }}'"):
        step = fix_workflow({"jobs": {"j": {"steps": [{"run": template}]}}})["jobs"]["j"]["steps"][0]
        env = {"PATH": "/usr/bin:/bin", "GH_ISSUE_TITLE": title}
        assert step["env"] == {"GH_ISSUE_TITLE": "${{ github.event.issue.title }}"}
        p = subprocess.run(["bash", "-c", step["run"]], cwd=tmp_path, env=env, capture_output=True, text=True)
        assert p.stdout == "[" + title + "]", (step["run"], p.stdout, p.stderr)


def test_fix_leaves_safe_steps_alone():
    fixed = fix_workflow(wf())
    assert fixed["jobs"]["triage"]["steps"][0] == wf()["jobs"]["triage"]["steps"][0]
    assert fixed["jobs"]["triage"]["steps"][2] == wf()["jobs"]["triage"]["steps"][2]
    assert fixed["jobs"]["triage"]["steps"][3] == wf()["jobs"]["triage"]["steps"][3]
    assert fixed["jobs"]["pr"]["steps"][1] == wf()["jobs"]["pr"]["steps"][1]


def test_fixed_workflow_is_clean():
    assert find_injections(fix_workflow(wf())) == []
