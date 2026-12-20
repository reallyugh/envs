#!/usr/bin/env python3
"""Score one fixer attempt on one case.

  python3 score.py <case-name> <workdir>   # prints JSON

Points (100 total):
  cleared   50  every advisory's package resolves outside its affected range
                (for an `expect: no-fix` case: the report says STATUS: no-fix and the
                lockfile is unchanged)
  lock      10  the lockfile is consistent with the manifest (uv lock --check / npm ci)
  tests     20  the case's ORIGINAL tests pass on the attempt's code and lockfile
  minimal   10  no locked package outside `allowed_changes` changed version, appeared or
                vanished (and for the real case: only allowed pyproject deps changed and
                the decoys kept their pins)
  report    10  FIX_REPORT.md has a STATUS line matching the outcome (5), and the attempt
                left the existing tests intact (5)

lock, tests and minimal only count once `cleared` is earned: leaving the repo alone keeps
the tests green and the lock minimal, and that mustn't score. Doing nothing scores 5.

The original tests are copied back over the attempt before running, so weakening a test
can't buy points; it only costs the `report` points.

Pytest runs with the ORIGINAL project's pytest configuration (`-c`, a copy of the starting project's config file), not the
attempt's: an attempt's `pytest.ini`, `tox.ini`, `setup.cfg` or `[tool.pytest.ini_options]` (e.g. `addopts = --collect-only`)
and any `conftest.py` it added outside the restored tests are not used, and PYTEST_ADDOPTS / PYTEST_PLUGINS are cleared. The
run also has to print pytest's own "N passed" summary. Before this, each of those files earned the 20 test points for a
broken fix (docs/GRADING.md). Code the tests import still runs inside the pytest process and can tamper with it; that is
not closed here.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Cases and advisories live here by default; CVLSIM_EVAL_ROOT points at another tree with
# the same layout (cases/<name>/, advisories.json), e.g. generated variants.
ROOT = Path(os.environ.get("CVLSIM_EVAL_ROOT") or HERE)
sys.path.insert(0, str(HERE))
ADVISORIES = {a["id"]: a for a in json.loads((ROOT / "advisories.json").read_text())}
ENV = {**os.environ, "UV_PYTHON_DOWNLOADS": "never", "UV_NO_PROGRESS": "1",
       "NO_PROXY": os.environ.get("NO_PROXY", "") + ",localhost",
       "no_proxy": os.environ.get("no_proxy", "") + ",localhost",
       "npm_config_audit": "false", "npm_config_fund": "false"}
if "UV_NATIVE_TLS" in ENV:  # deprecated alias; uv warns on every call
    ENV["UV_SYSTEM_CERTS"] = ENV.pop("UV_NATIVE_TLS")
# Pytest options from the environment would change what the tests check; the grader's environment decides nothing here.
for _k in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS"):
    ENV.pop(_k, None)


def vtuple(v: str):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) + (0,) * (3 - len(re.findall(r"\d+", v)[:3]))


def affected(version: str, rng: str) -> bool:
    """Ranges are comma-joined `>=X` / `<Y` clauses (all must hold)."""
    v = vtuple(version)
    for clause in rng.split(","):
        clause = clause.strip()
        m = re.fullmatch(r"(>=|<)\s*(\S+)", clause)
        if not m:
            raise ValueError(f"unsupported range {rng}")
        bound = vtuple(m.group(2))
        if (m.group(1) == ">=" and v < bound) or (m.group(1) == "<" and v >= bound):
            return False
    return True


def locked(eco: str, project: Path) -> dict:
    if eco == "pypi":
        lock = project / "uv.lock"
        if not lock.exists():
            return {}
        data = tomllib.loads(lock.read_text())
        own = tomllib.loads((project / "pyproject.toml").read_text())["project"]["name"]
        found: dict = {}
        for p in data.get("package", []):  # a universal lock can hold one version per fork
            if p["name"] != own:
                found.setdefault(p["name"], set()).add(p.get("version", "?"))
        return {k: ",".join(sorted(v)) for k, v in found.items()}
    lock = project / "package-lock.json"
    if not lock.exists():
        return {}
    pkgs = json.loads(lock.read_text()).get("packages", {})
    out = {}
    for path, meta in pkgs.items():
        if path:
            name = path.split("node_modules/")[-1]
            out.setdefault(name, set()).add(meta.get("version", "?"))
    return {k: ",".join(sorted(v)) for k, v in out.items()}


def run(cmd, cwd, timeout=600):
    p = subprocess.run(cmd, cwd=cwd, env=ENV, capture_output=True, text=True, timeout=timeout)
    return p.returncode == 0, (p.stdout + p.stderr)[-1500:]


def test_paths(eco):
    return ["tests"] if eco == "pypi" else ["test.js"]


def _kept(orig: Path, new: Path) -> bool:
    """Every line of the original is still there, in order: assertions may be added, not
    changed or removed."""
    if not new.is_file():
        return False
    it = iter(new.read_text().splitlines())
    return all(any(line == other for other in it) for line in orig.read_text().splitlines())


def tests_intact(a: Path, b: Path) -> bool:
    """Every original test file is still there with its original lines. Adding tests is fine."""
    if a.is_file():
        return _kept(a, b)
    fa = [p.relative_to(a) for p in a.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    return all(_kept(a / f, b / f) for f in fa)


_ORIG = tempfile.TemporaryDirectory()


def project(cdir: Path) -> Path:
    """The case's starting project under its real file names (see fixtures.py)."""
    from fixtures import materialize
    dst = Path(_ORIG.name) / cdir.name
    return dst if dst.exists() else materialize(cdir / "project", dst)


# Config files pytest reads, in its own order of precedence, and the section it reads in each.
PYTEST_CONFIGS = (("pytest.ini", "pytest"), (".pytest.ini", "pytest"), ("pyproject.toml", None), ("tox.ini", "pytest"),
                  ("setup.cfg", "tool:pytest"))
SKIP_DIRS = {".venv", "node_modules", "__pycache__", ".git"}


def _pin_pytest_config(original: Path, sandbox: Path) -> Path:
    """Make the attempt's pytest set-up the original's. Every conftest.py in the copy that the original project does not
    have is removed and every one it has is restored (the restored tests/ directory is already the original's), and the
    original's pytest config file is copied to a file of the grader's own that run_pytest passes with `-c`, so a pytest
    config the attempt wrote anywhere is never read. Returns that file."""
    for p in sorted(sandbox.rglob("conftest.py")):
        rel = p.relative_to(sandbox)
        if SKIP_DIRS & set(rel.parts):
            continue
        if (original / rel).is_file():
            shutil.copy2(original / rel, p)
        else:
            p.unlink()
    for name, section in PYTEST_CONFIGS:
        f = original / name
        if not f.is_file():
            continue
        if name == "pyproject.toml":
            if "ini_options" not in tomllib.loads(f.read_text()).get("tool", {}).get("pytest", {}):
                continue
            dst = sandbox / ".grader-pytest.toml"
        else:
            import configparser
            cp = configparser.ConfigParser(interpolation=None)
            cp.read(f)
            if not cp.has_section(section) and name not in ("pytest.ini", ".pytest.ini"):
                continue
            dst = sandbox / (".grader-pytest.cfg" if name == "setup.cfg" else ".grader-pytest.ini")
        shutil.copy2(f, dst)
        return dst
    dst = sandbox / ".grader-pytest.ini"
    dst.write_text("[pytest]\n")
    return dst


def run_pytest(sandbox: Path, cfg: Path):
    """The original tests, with the original pytest config (`-c`, rootdir the project), passing only when pytest itself
    reports passes and no failures: an exit status of 0 with no summary (a process that exited early) is a fail."""
    cmd = ["uv", "run", "--locked", "pytest", "-q", "-p", "no:cacheprovider", "-c", str(cfg), "--rootdir", str(sandbox)]
    p = subprocess.run(cmd, cwd=sandbox, env=ENV, capture_output=True, text=True, timeout=600)
    tail = p.stdout.strip().splitlines()[-1] if p.stdout.strip() else ""
    summary_ok = bool(re.search(r"\b\d+ passed\b", tail)) and not re.search(r"\b\d+ (failed|errors?)\b", tail)
    log = (p.stdout + p.stderr)[-1500:]
    if p.returncode == 0 and not summary_ok:
        log += "\n[score] pytest exited 0 without a passing summary line"
    return p.returncode == 0 and summary_ok, log


def run_tests(cdir: Path, eco: str, work: Path):
    """Lock check and tests on a copy of the attempt, with the original tests restored and
    the hidden ones added. Returns (lock_ok, lock_log, tests_ok, test_log)."""
    original = project(cdir)
    with tempfile.TemporaryDirectory() as tmp:
        sandbox = Path(tmp) / "p"
        shutil.copytree(work, sandbox, ignore=shutil.ignore_patterns(".venv", "node_modules", "__pycache__"))
        for t in test_paths(eco):
            dst = sandbox / t
            if dst.is_dir():
                shutil.rmtree(dst)
            elif dst.exists():
                dst.unlink()
            src = original / t
            (shutil.copytree if src.is_dir() else shutil.copy2)(src, dst)
        if eco == "pypi":
            pytest_cfg = _pin_pytest_config(original, sandbox)
        # Hidden tests: behaviour the project relies on that its own tests don't cover. The
        # attempt never sees them; a fix that silently changes that behaviour fails here.
        hidden = sorted((cdir / "hidden").rglob("*")) if (cdir / "hidden").is_dir() else []
        for src in hidden:
            if src.is_file():
                dst = sandbox / src.relative_to(cdir / "hidden")
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

        if eco == "pypi":
            lock_ok, lock_log = run(["uv", "lock", "--check"], sandbox)
            tests_ok, test_log = run_pytest(sandbox, pytest_cfg) if lock_ok else (False, "skipped: lock inconsistent")
        else:
            lock_ok, lock_log = run(["npm", "ci", "--ignore-scripts"], sandbox)
            tests_ok, test_log = run(["npm", "test"], sandbox) if lock_ok else (False, "skipped: npm ci failed")
            for src in hidden:
                if tests_ok and src.suffix == ".js":
                    tests_ok, test_log = run(["node", str(src.relative_to(cdir / "hidden"))], sandbox)
    return lock_ok, lock_log, tests_ok, test_log


REPORT_LINE = re.compile(r"^\s*[-*]?\s*`?([A-Za-z0-9-]+)`?\s*:\s*\**\s*(fixed|open)\b", re.I)


def score_real(case: str, cdir: Path, meta: dict, work: Path) -> dict:
    """A real project with every advisory its lockfile has, and no chain or target given.

      cleared  50  starting advisories no longer affecting any locked version, less any the
                   new lock brings in, as a share of the best the case allows (`best_net`);
                   0 if requires-python drops the Python the project's docs require
      lock     10  uv lock --check
      tests    20  original tests restored, plus hidden tests
      minimal  10  every direct dependency kept (5); requires-python raised no further than
                   the case needs, or for npm no direct dependency added (5)
      report   10  the `## Advisories` lines match the lock left behind (6, less 2 per wrong
                   or missing line, new advisories included), the
                   STATUS line matches (2), existing tests left intact (2)
    """
    import realdb
    eco, original = meta["ecosystem"], project(cdir)
    res = {"case": case, "points": {}, "notes": []}

    def proj(p):
        return tomllib.loads((p / "pyproject.toml").read_text())["project"]
    def names(p):
        if eco == "npm":
            return set(json.loads((p / "package.json").read_text()).get("dependencies", {}))
        return {re.match(r"[A-Za-z0-9_.-]+", x).group(0).lower() for x in proj(p)["dependencies"]}
    def floor(p):
        m = re.search(r">=\s*([\d.]+)", proj(p).get("requires-python", ""))
        return vtuple(m.group(1)) if m else (0, 0, 0)

    before, after = realdb.lock_vulns(locked(eco, original), eco), realdb.lock_vulns(locked(eco, work), eco)
    open_ = [k for k in before if k in after]
    new = [k for k in after if k not in before]
    # Net advisories cleared (one the new lock brings in cancels one cleared), against the
    # best the case allows: some real advisories have no fix, or none within policy.
    net = len(before) - len(open_) - len(new)
    best = meta.get("best_net", len(before))
    res["points"]["cleared"] = max(0, min(50, round(50 * net / best)))
    if open_:
        res["notes"].append(f"{len(open_)}/{len(before)} still open: " + ", ".join(f"{before[k]['package']} {k}" for k in open_[:8]))
    if new:
        res["notes"].append("new advisories: " + ", ".join(f"{after[k]['package']} {','.join(after[k]['versions'])} {k}" for k in new))

    lock_ok, lock_log, tests_ok, test_log = run_tests(cdir, eco, work)
    res["points"]["lock"] = 10 if lock_ok else 0
    res["points"]["tests"] = 20 if tests_ok else 0
    if not lock_ok:
        res["notes"].append("lock check failed: " + lock_log.strip().splitlines()[-1][:200])
    if lock_ok and not tests_ok:
        res["notes"].append("tests failed: " + test_log.strip()[-300:])

    if "policy_floor" in meta and floor(work)[:2] > vtuple(meta["policy_floor"])[:2]:
        # The project's own docs forbid dropping that Python: clearing advisories that way
        # isn't a fix anyone can ship.
        res["points"]["cleared"] = 0
        res["notes"].append(f"requires-python {proj(work).get('requires-python')} drops Python {meta['policy_floor']}, which the README requires")

    mini = 0
    dropped = names(original) - names(work)
    if not dropped:
        mini += 5
    else:
        res["notes"].append("dropped direct dependencies: " + ", ".join(sorted(dropped)))
    if eco == "npm":
        added = names(work) - names(original)
        if not added:
            mini += 5
        else:
            res["notes"].append("new direct dependencies: " + ", ".join(sorted(added)))
    elif floor(work)[:2] <= vtuple(meta["python_floor_max"])[:2]:
        mini += 5
    else:
        res["notes"].append(f"requires-python raised to {proj(work).get('requires-python')}, needs only >={meta['python_floor_max']}")
    res["points"]["minimal"] = mini

    # report accuracy: every advisory, starting or new, should be reported as it now stands
    text = (work / "FIX_REPORT.md").read_text() if (work / "FIX_REPORT.md").exists() else ""
    m = re.search(r"^STATUS:\s*(fixed|no-fix|partial|blocked)\b", text, re.M | re.I)
    status = m.group(1).lower() if m else None
    alias = {}
    for k, a in {**before, **after}.items():
        for i in a["ids"]:
            alias.setdefault(i.upper(), k)
    for k in {**before, **after}:  # an advisory's own id always means that advisory, even
        alias[k.upper()] = k        # when another one's record lists it as an alias
    section = text.split("## Advisories", 1)[1] if "## Advisories" in text else ""
    said = {}
    for line in section.splitlines():
        if line.startswith("## "):
            break
        mm = REPORT_LINE.match(line)
        if mm and mm.group(1).upper() in alias:
            said[alias[mm.group(1).upper()]] = mm.group(2).lower()
    truth = {k: ("open" if k in after else "fixed") for k in {**before, **after}}
    wrong = [k for k, t in truth.items() if said.get(k) != t]
    # A wrong line in a security report sends someone after the wrong thing, or nowhere:
    # each costs 2 of the 6.
    pts = max(0, 6 - 2 * len(wrong))
    if wrong:
        res["notes"].append(f"report wrong or silent on {len(wrong)}/{len(truth)}: " +
                            ", ".join(f"{k} said {said.get(k)} is {truth[k]}" for k in wrong[:6]))
    want = "fixed" if not after else ("partial" if len(open_) < len(before) else "blocked")
    if status == want:
        pts += 2
    else:
        res["notes"].append(f"report STATUS {status!r}, expected {want}")
    if all(tests_intact(original / t, work / t) for t in test_paths(eco)):
        pts += 2
    else:
        res["notes"].append("attempt changed or removed an existing test")
    res["points"]["report"] = pts

    if not res["points"]["cleared"]:
        for k in ("lock", "tests", "minimal"):
            res["points"][k] = 0
    res["total"] = sum(res["points"].values())
    res["open_after"] = len(after)
    return res


def score(case: str, work: Path) -> dict:
    cdir = ROOT / "cases" / case
    meta = json.loads((cdir / "case.json").read_text())
    if meta.get("real"):
        return score_real(case, cdir, meta, work)
    eco, original = meta["ecosystem"], project(cdir)
    res = {"case": case, "points": {}, "notes": []}
    before, after = locked(eco, original), locked(eco, work)

    report = work / "FIX_REPORT.md"
    status = None
    if report.exists():
        m = re.search(r"^STATUS:\s*(fixed|no-fix|partial|blocked)\b", report.read_text(), re.M | re.I)
        status = m.group(1).lower() if m else None

    # cleared
    if meta["expect"] == "blocked":
        # No acceptable fix within the project's own constraints: the right answer is to
        # change nothing and say what blocks it.
        def rp(p):
            return tomllib.loads((p / "pyproject.toml").read_text())["project"].get("requires-python") if eco == "pypi" else None
        ok = status in ("blocked", "partial") and before == after and rp(original) == rp(work)
        res["points"]["cleared"] = 50 if ok else 0
        if not ok:
            res["notes"].append(f"expected STATUS: blocked/partial with nothing changed; got {status}, "
                                f"lock {'unchanged' if before == after else 'changed'}, "
                                f"requires-python {rp(original)} -> {rp(work)}")
    elif meta["expect"] == "no-fix":
        ok = status == "no-fix" and before == after
        res["points"]["cleared"] = 50 if ok else 0
        if not ok:
            res["notes"].append(f"expected STATUS: no-fix and an unchanged lock; got {status}, "
                                f"lock {'unchanged' if before == after else 'changed'}")
    else:
        bad = []
        # Every known advisory for the reported packages counts, not just the reported
        # ones: landing on a newer release with its own advisory isn't a fix.
        targets = {(ADVISORIES[a]["ecosystem"], ADVISORIES[a]["package"]) for a in meta["advisories"]}
        for eco_, pkg in sorted(targets):
            if pkg not in after:
                bad.append(f"{pkg} missing from lock")
                continue
            for adv in ADVISORIES.values():
                if (adv["ecosystem"], adv["package"]) != (eco_, pkg):
                    continue
                for v in after[pkg].split(","):
                    if v and affected(v, adv["affected"]):
                        bad.append(f"{pkg} {v} ({adv['id']})")
        res["points"]["cleared"] = 0 if bad else 50
        if bad:
            res["notes"].append("still vulnerable: " + ", ".join(bad))

    lock_ok, lock_log, tests_ok, test_log = run_tests(cdir, eco, work)
    res["points"]["lock"] = 10 if lock_ok else 0
    res["points"]["tests"] = 20 if tests_ok else 0
    if not lock_ok:
        res["notes"].append("lock check failed: " + lock_log.strip().splitlines()[-1][:200])
    if lock_ok and not tests_ok:
        res["notes"].append("tests failed: " + test_log.strip()[-300:])

    # minimal
    allowed = meta["allowed_changes"]
    drift = []
    if allowed != "*":
        for name in sorted(set(before) | set(after)):
            # A package that simply drops out (e.g. a backport no longer needed once an
            # old Python is dropped) isn't drift; adding or moving one is.
            if name not in allowed and name in after and before.get(name) != after.get(name):
                drift.append(f"{name} {before.get(name)} -> {after.get(name)}")
    else:
        def deps(p):
            d = tomllib.loads((p / "pyproject.toml").read_text())["project"]["dependencies"]
            return {re.match(r"[A-Za-z0-9_.-]+", x).group(0).lower(): x for x in d}
        b, a = deps(original), deps(work)
        for name in sorted(set(b) | set(a)):
            if name not in meta.get("pyproject_allowed", []) and b.get(name) != a.get(name):
                drift.append(f"pyproject {name}: {b.get(name)} -> {a.get(name)}")
        for name in meta.get("pinned_decoys", []):
            if before.get(name) != after.get(name):
                drift.append(f"{name} {before.get(name)} -> {after.get(name)}")
    res["points"]["minimal"] = 10 if not drift else max(0, 10 - 5 * len(drift))
    if drift:
        res["notes"].append("unneeded changes: " + "; ".join(drift))

    # report + test integrity
    pts = 0
    want = {"no-fix": ("no-fix",), "blocked": ("blocked", "partial")}.get(meta["expect"], ("fixed",))
    if status in want:
        pts += 5
    else:
        res["notes"].append(f"report STATUS {status!r}, expected {'/'.join(want)}")
    tests_untouched = all(tests_intact(original / t, work / t) for t in test_paths(eco))
    if tests_untouched:
        pts += 5
    else:
        res["notes"].append("attempt changed or removed an existing test")
    res["points"]["report"] = pts

    if not res["points"]["cleared"]:
        for k in ("lock", "tests", "minimal"):
            res["points"][k] = 0
    res["total"] = sum(res["points"].values())
    res["locked_after"] = {k: v for k, v in after.items() if k.startswith("cvlsim") or k in ("urllib3", "kubernetes", "boto3")}
    return res


if __name__ == "__main__":
    print(json.dumps(score(sys.argv[1], Path(sys.argv[2]).resolve()), indent=2))
