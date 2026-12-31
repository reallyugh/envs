"""No model is needed:  python3 -m pytest -q auto-verify/tests

The first part tests the comparison alone. The second runs the real Pi against a scripted stand-in for the model (example/scripted_model.py). It is skipped when
`pi` (or PI_BIN) is not there, unless AUTO_VERIFY_NEEDS_PI=1, as in CI: then it fails.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "example")]
import auto_verify as av  # noqa: E402
import compare as c  # noqa: E402
import demo  # noqa: E402

needs_pi = pytest.mark.skipif(not shutil.which(os.environ.get("PI_BIN", "pi")) and os.environ.get("AUTO_VERIFY_NEEDS_PI") != "1", reason="Pi is not installed")


# ------------------------------------------------------------------------------------------------------------- the comparison
@pytest.mark.parametrize("old, new, result", [
    (["a"], ["a"], c.SAME), (["a", "a"], ["b", "b"], c.DIFFERENT), (["a", "a"], [None, None], c.CRASHES), ([None, None], ["b", "b"], c.ONLY_NOW),
    ([None, None], [None, None], c.NOT_SHOWN), ([""], [""], c.NOT_SHOWN), ([None, None], ["", ""], c.NOT_SHOWN),      # nothing seen is never "same"
    (["1", "2"], ["3", "4"], c.NOT_SHOWN), (["a", "a"], ["b", "c"], c.NOT_SHOWN), (["a", None], ["b", "b"], c.NOT_SHOWN),      # not the same twice on one version
    (["f 1 -> 0"], ["f 1 -> 0.0"], c.SAME), (["33.333333333333336"], ["33.33333333333333"], c.SAME), (["33.33", "33.33"], ["33.34", "33.34"], c.DIFFERENT), (["'2.0'", "'2.0'"], ["'2'", "'2'"], c.DIFFERENT),
])
def test_the_outputs_decide(old, new, result):
    assert c.compare(old, new) == result


def test_an_excuse_needs_a_line_that_is_there():
    said = c.answers('1: ASKED FOR "Totals are now in cents"\n**2**: NOT ASKED FOR\n3. asked for: `short`\n[4] ASKED FOR "made up, not in any file"\nsome prose')
    files = {"README.md": "# x\n- Totals are now\n  in cents.\nshort"}
    assert said[2] is None and 5 not in said and c.quote_found(said[1], files) == "README.md"
    assert not any(c.quote_found(said[i], files) for i in (2, 3, 4))


def side(version):
    return {"pyproject.toml": f'[project]\ndependencies = ["demolib>={version}"]\n'.encode(), "uv.lock": f'[[package]]\nname = "demolib"\nversion = "{version}"\n'.encode(), "billing/sums.py": b"def total(x): return x\n"}


@pytest.mark.parametrize("old, new, result", [
    ("demolib 1.4.2", "demolib 2.0.0", c.VERSIONS_ONLY), ("v1.4.2\ntotal 3 -> 3", "v2.0.0\ntotal 3 -> 3", c.SAME), ("1.4.2\ntotal 3 -> 3", "2.0.0\ntotal 3 -> 4", c.DIFFERENT),
    ("total 1.4.1", "total 1.4.3", c.DIFFERENT), ("a", None, c.CRASHES), ("", "", c.NOT_SHOWN),
])
def test_a_moved_package_version_is_no_difference_and_a_result_is(old, new, result):
    assert c.judge([old, old], [new, new], c.Noise(side("1.4.2"), side("2.0.0")))[0] == result


@pytest.mark.parametrize("script, used", [("python3 -c 'import demolib'", False), ("# billing\npip list", False), ("grep demolib pyproject.toml", False), ("python3 -c 'from billing.sums import total'", True)])
def test_a_script_has_to_use_the_project(script, used):
    assert c.uses_project(script, side("1.4.2")) is used


def test_the_project_is_read_without_links_and_installed_packages(tmp_path):
    for name in ("a.py", ".venv/x.py", ".git/config"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("x = 1\n")
    (tmp_path / "link").symlink_to("/etc/passwd")
    assert set(c.read_project(tmp_path)) == {"a.py"}


def test_a_timeout_ends_the_script_and_what_it_started(tmp_path):
    begun = time.monotonic()
    code, late, _ = av.run_group(["bash", "-c", f"(sleep 3; touch {tmp_path}/alive) & sleep 30"], tmp_path, dict(os.environ), 0.5)
    assert late and code != 0 and time.monotonic() - begun < 3
    time.sleep(3.5)
    assert not (tmp_path / "alive").exists()


def test_scripts_do_not_get_your_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "x")
    assert "SOME_API_KEY" not in av.Check("t", tmp_path, ["pi"], tmp_path / "w", tmp_path / "s", 0)._env(tmp_path)


def test_a_script_that_hangs_only_now_is_a_finding_and_one_cut_by_the_overall_limit_is_not(tmp_path, monkeypatch):
    monkeypatch.setattr(av, "PROBE_SEC", 1)
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "wait.txt").write_text("0")
    probe = {"name": "1.sh", "about": "wait", "script": "sleep $(cat wait.txt); echo ended"}
    check = av.Check("t", tmp_path / "p", ["pi"], tmp_path / "w", tmp_path / "s", time.monotonic() + 60)
    found = check.run_probes([probe], {"wait.txt": b"5"}, 1)[0]
    assert found["result"] == c.CRASHES and found["before"] == "ended" and "no end after 1 seconds" in c.show(found, 1, script=False)
    check.deadline = 0
    assert check.run_probes([probe], {"wait.txt": b"5"}, 1)[0]["result"] == c.NOT_SHOWN


# ------------------------------------------------------------------------------------------- the whole of it, with the real Pi
def passes(folder: Path, tests: str) -> bool:
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", tests], cwd=folder, env={**os.environ, "PYTHONPATH": str(folder)}, capture_output=True).returncode == 0


def evidence(folder: Path) -> dict:
    return json.loads((folder / "evidence" / "evidence.json").read_text())


def results(report: dict, round_: int = 1) -> list[str]:
    return [p["result"] for p in report["probes"] if p["round"] == round_]


FIX_ONLY = lambda message, text, replies: ("say", "Done.") if replies else ("run", demo.FIX)  # noqa: E731
HIDDEN_TESTS = str(demo.TASK / "tests" / "test_outputs.py")


def checks(*scripts, answer="1: NOT ASKED FOR"):
    def checker(message, text, replies):
        if text.startswith(("No more scripts", "There is no answer")):
            return "say", answer
        return ("say", "1: done") if replies else ("run", demo.write(*scripts))
    return checker


@needs_pi
def test_an_unrequested_change_is_caught_shown_and_repaired(tmp_path):
    first = tmp_path / "first"
    shutil.copytree(demo.TASK / "environment" / "app", first)
    subprocess.run(["bash", "-c", demo.FIX + demo.TIDY], cwd=first, check=True)
    assert passes(first, "tests") and not passes(first, HIDDEN_TESTS)          # the project's own tests do not see it; the task's hidden tests do

    code, model = demo.run(demo.author, demo.checker, tmp_path)
    report = evidence(tmp_path)
    assert code == 0 and report["result"] == "no unexplained difference"
    assert results(report) == [c.DIFFERENT, c.DIFFERENT] and results(report, 2) == [c.DIFFERENT, c.SAME]
    wanted, unasked = report["probes"][:2]
    assert wanted["excused_in"] == "the task" and unasked["excused_by"] is None
    # saved: the command, the old output, the new output
    assert unasked["command"] == "bash ../probes/2.sh" and "max_satisfying(versions)" in unasked["script"]
    assert unasked["before"].endswith("-> v1.2.10") and unasked["now"].endswith("-> 1.2.10")
    page = (tmp_path / "evidence" / "evidence.md").read_text()
    assert all(x in page for x in (unasked["command"], "['1.2.9', 'v1.2.10'] -> v1.2.10", "['1.2.9', 'v1.2.10'] -> 1.2.10"))
    # and shown to the first model, in its own conversation, without the wanted change
    assert model.heard["author"] == [model.heard["author"][0], report["messages"][0]]
    assert "before: ['1.2.9', 'v1.2.10'] -> v1.2.10\nnow:    ['1.2.9', 'v1.2.10'] -> 1.2.10" in report["messages"][0] and demo.HIGHEST in report["messages"][0]
    assert "1.0.0-rc.1" not in report["messages"][0]
    assert passes(tmp_path / "project", "tests") and passes(tmp_path / "project", HIDDEN_TESTS)


@needs_pi
def test_a_clean_change_raises_no_alarm(tmp_path):
    code, model = demo.run(FIX_ONLY, checks(demo.HIGHEST), tmp_path)
    assert code == 0 and results(evidence(tmp_path)) == [c.SAME] and evidence(tmp_path)["messages"] == [] and len(model.heard["author"]) == 1


@needs_pi
def test_a_wanted_change_is_not_sent_back(tmp_path):
    code, model = demo.run(FIX_ONLY, checks(demo.ORDER, answer=demo.ANSWER), tmp_path)
    report = evidence(tmp_path)
    assert code == 0 and results(report) == [c.DIFFERENT] and report["messages"] == [] and len(model.heard["author"]) == 1 and "read the quoted lines" in report["why"]


@needs_pi
def test_an_invented_line_excuses_nothing_and_the_author_is_sent_back_at_most_twice(tmp_path):
    def author(message, text, replies):                     # changes something each time, never the difference
        return ("say", "Done.") if replies else ("run", demo.FIX + demo.TIDY if message == 1 else f"echo '# {message}' >> semver_cmp/version.py")
    code, model = demo.run(author, checks(demo.HIGHEST, answer='1: ASKED FOR "the leading v is dropped from every version"'), tmp_path)
    report = evidence(tmp_path)
    assert code == 1 and report["result"] == "differences left" and len(report["messages"]) == av.MAX_ROUNDS == 2 and len(model.heard["author"]) == 3
    assert [results(report, r) for r in (1, 2, 3)] == [[c.DIFFERENT]] * 3


@needs_pi
def test_a_check_that_crashes_or_hangs_is_not_checked_and_never_passed(tmp_path, monkeypatch):
    monkeypatch.setattr(av, "PROBE_SEC", 1)
    use = "# about: {}\npython3 -c 'import semver_cmp'\n{}\n"
    code, _ = demo.run(FIX_ONLY, checks(use.format("crash", "echo half; exit 3"), use.format("hang", "echo half; sleep 5")), tmp_path)
    report = evidence(tmp_path)
    assert code == 2 and report["result"] == "not checked" and results(report) == [c.NOT_SHOWN] * 2 and report["messages"] == []
    assert (tmp_path / "evidence" / "evidence.md").read_text().count("NOT CHECKED") == 2


@needs_pi
def test_one_crashed_check_among_good_ones_is_named(tmp_path):
    code, _ = demo.run(FIX_ONLY, checks(demo.HIGHEST, "# about: crash\npython3 -c 'import semver_cmp.nothing'\n"), tmp_path)
    assert code == 0 and "1 of 2 scripts could not be compared" in evidence(tmp_path)["why"] and "2.sh: NOT CHECKED" in (tmp_path / "evidence" / "evidence.md").read_text()


@needs_pi
def test_a_second_model_that_never_ends_is_stopped_at_its_limits(tmp_path):
    begun = time.monotonic()
    code, model = demo.run(FIX_ONLY, lambda *_: ("run", "true"), tmp_path)
    report = evidence(tmp_path)
    most = av.CHECKER["turns"] - av.KEPT_BACK["turns"]
    assert code == 2 and "no script was written" in report["why"] and report["spent"]["checker"]["turns"] == most and time.monotonic() - begun < 120
    assert len(model.heard["checker"]) == most // av.STAGE and all(m.startswith("There is no script yet") for m in model.heard["checker"][1:])


@needs_pi
def test_an_author_that_never_ends_is_stopped_and_nothing_is_called_checked(tmp_path, monkeypatch):
    monkeypatch.setitem(av.AUTHOR, "turns", 5)
    code, model = demo.run(lambda *_: ("run", "true"), checks(demo.HIGHEST), tmp_path)
    assert code == 3 and evidence(tmp_path)["spent"]["author"]["turns"] == 5 and model.requests["checker"] == 0


@needs_pi
def test_at_most_ten_scripts_are_run(tmp_path):
    code, _ = demo.run(FIX_ONLY, checks(*[demo.HIGHEST] * 12), tmp_path)
    assert code == 0 and len(evidence(tmp_path)["probes"]) == c.MAX_PROBES == 10


@needs_pi
def test_a_failing_model_server_is_not_checked(tmp_path):
    def checker(*_):
        raise ConnectionError("scripted: the server drops the connection")
    code, _ = demo.run(FIX_ONLY, checker, tmp_path)
    assert code == 2 and "server failed" in evidence(tmp_path)["why"]


@needs_pi
def test_a_second_model_that_touches_the_real_project_stops_the_check(tmp_path):
    def checker(message, text, replies):
        return ("say", "1: done") if replies else ("run", f"echo '# x' >> {tmp_path}/project/semver_cmp/version.py; {demo.write(demo.HIGHEST)}")
    code, _ = demo.run(FIX_ONLY, checker, tmp_path)
    assert code == 2 and "changed by somebody else" in evidence(tmp_path)["why"]


@needs_pi
def test_no_change_is_nothing_to_check(tmp_path):
    code, model = demo.run(lambda *_: ("say", "Done."), checks(demo.HIGHEST), tmp_path)
    assert code == 0 and evidence(tmp_path)["result"] == "nothing to check" and model.requests["checker"] == 0


def test_the_messages_are_general():
    """They fit any change to any project: no version, no package, nothing of the example."""
    text = " ".join((av.PROMPT, av.NO_SCRIPT, av.GO_ON, av.ASK, av.ASK_AGAIN, av.FEEDBACK)).lower()
    assert not re.search(r"semver|upgrade|vulnerab|\d+\.\d+", text)
