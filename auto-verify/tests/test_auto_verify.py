"""No model is needed:  python3 -m pytest -q auto-verify/tests

The first part tests the comparison alone. The second runs the real Pi against a scripted stand-in for the model (example/scripted_model.py). It is skipped when
`pi` (or PI_BIN) or uv is not there, unless AUTO_VERIFY_NEEDS_PI=1, as in CI: then it fails.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "example")]
import auto_verify as av  # noqa: E402
import compare as c  # noqa: E402
import demo  # noqa: E402
from scripted_model import ScriptedModel  # noqa: E402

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


# ---------------------------------------------------------------------------- "not checked" is never "no difference", and nothing goes on
CALC = {"calc.py": "def double(x):\n    return x * 2\n"}
DOUBLE = "# about: double\npython3 -c 'import calc; print(calc.double(4))'\n"
WRONG = "sed -i 's/x \\* 2/x * 3/' calc.py"
needs_uv = pytest.mark.skipif(not shutil.which("uv") and os.environ.get("AUTO_VERIFY_NEEDS_PI") != "1", reason="uv is not installed")


def commands(*each):
    """An author that runs one command for each message it gets."""
    return lambda message, text, replies: ("say", "Done.") if replies else ("run", each[min(message, len(each)) - 1])


def run_cli(folder: Path, files: dict, author, checker, *options, env=None, stop_after=None):
    """The real command line on a small project: (exit code, evidence)."""
    for name, text in files.items():
        (folder / "project" / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / "project" / name).write_text(text)
    (folder / "task.md").write_text("Change the project as described.")
    with ScriptedModel(author, checker) as model:
        args = model.configure_pi(folder / "home")
        proc = subprocess.Popen([sys.executable, "-B", str(HERE / "auto_verify.py"), "--task", str(folder / "task.md"), "--project", str(folder / "project"), "--out", str(folder / "evidence"), *options, "--", *args],
                                env={**os.environ, "HOME": str(folder / "home"), "PI_OFFLINE": "1", "PYTHONDONTWRITEBYTECODE": "1", **(env or {})})
        if stop_after:
            while not stop_after():
                assert proc.poll() is None
                time.sleep(0.05)
            proc.terminate()
        code = proc.wait(120)
    return code, evidence(folder) if (folder / "evidence").exists() else None


@needs_pi
def test_a_finding_that_can_no_longer_be_compared_is_not_checked(tmp_path):
    flaky = "sed -i 's/return x \\* 3/import os; return os.getpid()/' calc.py"
    code, report = run_cli(tmp_path, CALC, commands(WRONG, flaky), checks(DOUBLE, "# about: name\npython3 -c 'import calc; print(calc.__name__)'\n"))
    assert results(report) == [c.DIFFERENT, c.SAME] and results(report, 2) == [c.NOT_SHOWN, c.SAME]
    assert code == 2 and report["result"] == "not checked" and "1.sh" in report["why"]


@needs_pi
def test_a_script_the_time_did_not_reach_is_not_checked(tmp_path, monkeypatch):
    real = av.Check._once

    def once(self, probe, side):                            # the time runs out while the first script runs
        self.deadline = 0
        return real(self, probe, side)
    monkeypatch.setattr(av.Check, "_once", once)
    code, _ = demo.run(FIX_ONLY, checks(demo.HIGHEST, demo.ORDER), tmp_path)
    assert results(evidence(tmp_path)) == [c.SAME, c.NOT_SHOWN] and code == 2 and "time ran out" in evidence(tmp_path)["why"]


def test_without_pi_it_is_not_checked_and_says_so(tmp_path):
    code, report = run_cli(tmp_path, CALC, commands("true"), checks(DOUBLE), env={"PI_BIN": "/nonexistent/pi"})
    assert code == 2 and report["result"] == "not checked" and "/nonexistent/pi" in report["why"]


def test_any_crash_of_the_check_is_not_checked_with_evidence(tmp_path, monkeypatch):
    def crash(*_):
        raise ZeroDivisionError("a bug of ours")
    (tmp_path / "p").mkdir()
    (tmp_path / "t").write_text("x")
    for i, where in enumerate(("_run", "__init__")):
        with monkeypatch.context() as m:
            m.setattr(av.Check, where, crash)
            assert av.main(["--task", str(tmp_path / "t"), "--project", str(tmp_path / "p"), "--out", str(tmp_path / str(i))]) == 2
        assert "a bug of ours" in json.loads((tmp_path / str(i) / "evidence.json").read_text())["why"]


def wheel(folder: Path, version: str, sign: str) -> None:
    folder.mkdir(exist_ok=True)
    with zipfile.ZipFile(folder / f"demolib-{version}-py3-none-any.whl", "w") as z:
        info = f"demolib-{version}.dist-info"
        z.writestr("demolib.py", f"def money(x):\n    return '{sign}' + str(x)\n")
        z.writestr(f"{info}/METADATA", f"Metadata-Version: 2.1\nName: demolib\nVersion: {version}\n")
        z.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        z.writestr(f"{info}/RECORD", f"demolib.py,,\n{info}/METADATA,,\n{info}/WHEEL,,\n{info}/RECORD,,\n")


BILL = {"bill.py": "import demolib\ndef total(x):\n    return demolib.money(x)\n"}
TOTAL = "# about: total\npython3 -c 'import bill; print(bill.total(3))'\n"


@needs_pi
@needs_uv
@pytest.mark.parametrize("kind", ["requirements.txt", "uv.lock"])
def test_an_update_is_compared_with_both_versions_really_installed(tmp_path, kind):
    wheel(tmp_path / "wheels", "1.0", "$")
    wheel(tmp_path / "wheels", "2.0", "USD ")
    if kind == "uv.lock":
        files = {**BILL, "pyproject.toml": f'[project]\nname = "bill"\nversion = "1"\nrequires-python = ">=3.12"\ndependencies = ["demolib==1.0"]\n[tool.uv]\nno-index = true\nfind-links = ["{tmp_path}/wheels"]\n'}
        (tmp_path / "lock").mkdir()
        (tmp_path / "lock" / "pyproject.toml").write_text(files["pyproject.toml"])
        subprocess.run(["uv", "lock", "-q"], cwd=tmp_path / "lock", check=True)
        files["uv.lock"] = (tmp_path / "lock" / "uv.lock").read_text()
        update = "sed -i s/==1.0/==2.0/ pyproject.toml && uv lock -q"
    else:
        files, update = {**BILL, kind: f"--no-index\n--find-links {tmp_path}/wheels\ndemolib==1.0\n"}, "sed -i s/==1.0/==2.0/ requirements.txt"
    code, report = run_cli(tmp_path, files, commands(update, "true"), checks(TOTAL))
    assert code == 1 and results(report) == [c.DIFFERENT] and (report["probes"][0]["before"], report["probes"][0]["now"]) == ("$3", "USD 3")


@needs_pi
@needs_uv
@pytest.mark.parametrize("files, change", [
    ({"requirements.txt": "--no-index\ndemolib==1.0\n"}, "sed -i s/1.0/2.0/ requirements.txt"),                       # cannot be installed
    ({"uv.lock": "not a lock file\n", "pyproject.toml": "[project]\nname = 'x'\n"}, "echo '# x' >> uv.lock"),          # `uv sync` fails
    ({"package.json": '{"dependencies": {"a": "1"}}'}, "sed -i s/1/2/ package.json"),                                  # we install none of these
    ({"requirements-dev.txt": "a==1\n", "requirements.txt": ""}, "sed -i s/1/2/ requirements-dev.txt"),
    ({"pyproject.toml": "[project]\nname = 'x'\n"}, "echo 'dependencies = [\"a\"]' >> pyproject.toml"),
])
def test_an_update_that_was_not_installed_is_not_checked(tmp_path, files, change):
    code, report = run_cli(tmp_path, {**CALC, **files}, commands(change), checks(DOUBLE))
    assert code == 2 and "install" in report["why"]


@needs_pi
def test_an_update_without_uv_is_not_checked(tmp_path):
    (tmp_path / "bin").mkdir()
    for name in ("pi", "node", "bash", "python3", "sed", "cat", "realpath", "dirname", "env"):
        (tmp_path / "bin" / name).symlink_to(shutil.which(os.environ.get("PI_BIN", "pi") if name == "pi" else name))
    code, report = run_cli(tmp_path, {**CALC, "uv.lock": "version = 1\n"}, commands("echo '# x' >> uv.lock"), checks(DOUBLE), env={"PATH": str(tmp_path / "bin")})
    assert code == 2 and "uv is not installed" in report["why"]


def test_a_shell_is_stopped_before_it_goes_on_with_its_next_command(tmp_path):
    for i in range(25):
        av.run_group(["bash", "-c", f"setsid bash -c 'sleep 60; touch {tmp_path}/{i}' & sleep 0.05"], tmp_path, dict(os.environ), 30)
    assert not list(tmp_path.iterdir())


@needs_pi
@pytest.mark.parametrize("how", ["time limit", "SIGTERM", "left in the background"])
def test_nothing_goes_on_after_the_end(tmp_path, how):
    late = f"touch {tmp_path}/started; sleep 6; echo '# late' >> calc.py"
    command = f"setsid nohup bash -c \"{late}\" >/dev/null 2>&1 & sleep 1" if how == "left in the background" else late
    code, report = run_cli(tmp_path, CALC, commands(command), checks(DOUBLE), *(["--max-minutes", "0.07"] if how == "time limit" else []),
                           stop_after=(tmp_path / "started").exists if how == "SIGTERM" else None)
    assert (tmp_path / "started").exists() and code == {"time limit": 3, "SIGTERM": 2, "left in the background": 0}[how] and report
    time.sleep(7)
    assert (tmp_path / "project" / "calc.py").read_text() == CALC["calc.py"]


@needs_pi
@pytest.mark.parametrize("change", ["chmod +x calc.py", "ln -s /etc/hostname link", "head -c 2000000 /dev/zero > big.sql", "chmod +x calc.py; echo '# x' >> calc.py"])
def test_a_change_we_cannot_see_is_not_checked(tmp_path, change):
    code, report = run_cli(tmp_path, CALC, commands(change), checks(DOUBLE))
    assert code == 2 and "not compared" in report["why"]


def test_the_messages_are_general():
    """They fit any change to any project: no version, no package, nothing of the example."""
    text = " ".join((av.PROMPT, av.NO_SCRIPT, av.GO_ON, av.ASK, av.ASK_AGAIN, av.FEEDBACK)).lower()
    assert not re.search(r"semver|upgrade|vulnerab|\d+\.\d+", text)
