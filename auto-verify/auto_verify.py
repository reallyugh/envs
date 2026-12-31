#!/usr/bin/env python3
"""Auto-verify for the Pi coding agent: when the model says it is done, run the project as it was and as it is now, and compare.

    python3 auto-verify/auto_verify.py --task TASK.md --project DIR --out EVIDENCE_DIR -- --provider NAME --model ID

Who does what:
  the author      Pi, working in DIR on the task.
  the checker     a second Pi with a fresh conversation, started when the author says it is done. It gets the task, the diff and copies of both versions,
                  and writes scripts that call the project and print the results.
  this program    runs each script in both versions, on fresh copies, and compares the outputs (compare.py). No model decides whether they differ.
  the checker     may excuse a difference only by quoting the line of the task or of the project that asks for it. This program looks the line up.
  the author      gets what is left, with the script and both outputs, at most twice.

Exit code: 0 no unexplained difference, 1 differences are left, 2 not checked, 3 the author did not finish.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import compare as c

AUTHOR = {"turns": 100, "tokens": 65536}        # generated tokens; repairs count too
CHECKER = {"turns": 60, "tokens": 32768}        # the checker's own
KEPT_BACK = {"turns": 12, "tokens": 6144}       # of these, for "is it asked for?"
STAGE = 12                                      # turns after which we look whether there is a script yet
CHECKER_SEC, PROBE_SEC, INSTALL_SEC = 1200, 90, 600     # for one message to the checker; for one run of one script; for installing one version
MAX_ROUNDS = 2                                  # times the author is sent back
MAX_LISTED = 80                                 # files of the project named in the first message
KEEP_OUTPUT = 100_000                           # characters of a script's output kept as evidence
RUN_PROBE = 'exec bash "$1" 2>/dev/null'        # what counts is what a script prints
PASSED_ON = ("PATH", "LANG", "LC_ALL", "TZ", "SSL_CERT_FILE", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")
COMPARE = """#!/usr/bin/env bash
# bash compare.sh probes/1.sh : runs one probe in before/ and in project/ and shows both
p=$(realpath "$1"); for d in before project; do echo "=== $d"; (cd "$(dirname "$0")/$d" && export PYTHONPATH=$PWD APP_DIR=$PWD PATH="$PWD/.venv/bin:$PATH" && bash "$p"); echo "(exit $?)"; done
"""

PROMPT = """Another engineer was given the task below and says it is finished. Help find out whether it works, by running it. You have not seen how they worked, and "it is done" is not evidence. Neither is reading the code and finding it reasonable.

You are in the folder `{work}`. Everything you need is in it, and nothing in it is handed in.
- `before/`: the project as it was when they started.
- `project/`: the project as they left it. Both are installed and ready to run.
- `probes/`: empty. Your scripts go here.

A probe is a small script that uses the project and prints the values it gets. It does not judge them. Afterwards every probe is run in `before/` and in `project/`, and the two outputs are compared, line by line, by a program. So:
1. Read the change. Then, within your first few commands, write `probes/1.sh` for the part of the project it touches most directly, and try it. A simple script that runs is worth more than a long search: you can improve it later.
2. Then work out which other parts of the project the change can affect, and write a probe for each: `probes/2.sh` and so on, at most {max_probes}. Write each one as soon as you know what to call. Its first line is `# about: ` and what it looks at. It is started inside the project folder, once in each version, so use relative paths (for example `uv run python - <<'EOF'`, then import the project's own code and print results). Call what the project offers, with inputs you choose from those it is meant to handle: ordinary ones, and ones at the edges of what it accepts. How it refuses nonsense does not matter. Print each input with its result, one per line.
3. Print only what the project's own code gives back. Which versions are installed, what a dependency file says, and what an installed package looks like inside are not results of the project, and are not counted. The same script must work in both versions and print the same thing every time it is run on the same version: no paths and no times.
4. Try each with `bash compare.sh probes/1.sh` and repair a probe that breaks because of its own mistake. A difference between the two versions is a finding: leave it.

Do not repair `project/`: it is a copy. Stay inside this folder. End with one line per probe.

=== The task they were given ===
{task}

=== What they changed ===
{diff}

=== The files of the project ===
{files}
"""

NO_SCRIPT = """There is no script yet that can be used: {why}. Without one nothing can be checked. Write `probes/1.sh` with your next command, before you look at anything else: call the project's own code for the part the change touches most directly, with two or three ordinary inputs, and print each input with its result. Then try it with `bash compare.sh probes/1.sh`, and go on from there."""

GO_ON = """{scripts} so far. Write probes for the parts of the project that the change can affect and that have none yet, then end with one line per probe."""

ASK = """No more scripts are needed. A program ran your probes in both versions. These did not give the same result:

{items}

For each number, say whether this difference is asked for. It is asked for only if the task, or the project's own files, say that the project should now behave this way. The release notes of a package do not count: they say what the package does, not what this project should do. You may look for the line in `before/` with one or two commands. If you find none, it is not asked for. Answer with one line per number, nothing else:

<number>: ASKED FOR "<the line that says so, word for word>"
<number>: NOT ASKED FOR"""

ASK_AGAIN = """There is no answer yet for: {numbers}. Reply now, without running anything, with exactly one line for each of these numbers:

<number>: ASKED FOR "<the line that says so, word for word>"
<number>: NOT ASKED FOR"""

FEEDBACK = """Your work was checked by running the project as it was before your change and as it is now, with the same script and the same inputs. {what}

{items}

Look into each one. If the project should still behave as before, or as its own documentation says, fix the cause, within the project's rules. If the difference is right, leave it and say why in your report. Afterwards run the project's tests again, bring your report up to date, and finish as you were asked to."""

# files that say what is installed, besides those compare.py knows
MORE_DEPENDENCIES = re.compile(r"(^|/)(setup\.py|requirements/[^/]+\.(txt|in)|(pdm|yarn)\.lock|pylock[^/]*\.toml|environment\.ya?ml|\.python-version|pnpm-lock\.yaml|pom\.xml|build\.gradle(\.kts)?|Gemfile(\.lock)?|composer\.(json|lock)|(Dockerfile|Containerfile)[^/]*)$")
EXIT = {"no unexplained difference": 0, "nothing to check": 0, "differences left": 1, "not checked": 2, "author did not finish": 3}


def children() -> set[int]:
    """Every running process below this one. Pi starts each command in a process group of its own, so killing Pi's group does not reach them."""
    if Path("/proc/self/stat").exists():
        rows = []
        for f in Path("/proc").glob("[0-9]*/stat"):
            try:
                state, parent = f.read_text(errors="replace").rpartition(")")[2].split()[:2]
            except OSError:                                 # it ended just now
                continue
            rows.append((int(f.parent.name), int(parent), state))
    else:
        ps = subprocess.Popen(["ps", "-A", "-o", "pid=,ppid=,stat="], stdout=subprocess.PIPE, text=True)
        rows = [(int(x[0]), int(x[1]), x[2]) for x in map(str.split, ps.communicate()[0].splitlines()) if int(x[0]) != ps.pid]
    below, more = set(), {os.getpid()}
    while more:
        more = {pid for pid, parent, _ in rows if parent in more} - below
        below |= more
    return below - {pid for pid, _, state in rows if state.startswith("Z")}


def stop_all(but: set[int]) -> None:
    """Freezes everything first and kills it then: a shell whose `sleep` is killed before it would go on with its next command."""
    def send(sig: int, pids: set[int]) -> None:
        for pid in pids:
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
    frozen: set[int] = set()
    for _ in range(200):
        left = children() - but
        if not left:
            return
        if left <= frozen:
            send(signal.SIGKILL, left)
            time.sleep(0.02)
        else:                                               # and again, for what was started meanwhile
            send(signal.SIGSTOP, left)
            frozen |= left
    raise RuntimeError(f"these processes could not be stopped: {sorted(left)}")


def run_group(argv: list[str], cwd: Path, env: dict[str, str], seconds: float, on_line=None) -> tuple[int | None, bool, str]:
    """(exit code, out of time, the end of its output). Nothing it started is left on return. `on_line` returns True to stop it."""
    if sys.platform == "linux":
        ctypes.CDLL(None).prctl(36, 1, 0, 0, 0)             # PR_SET_CHILD_SUBREAPER: what its parent leaves behind becomes our child, not init's
    others, late, proc = children(), threading.Event(), None
    timer = threading.Timer(max(0.1, seconds), lambda: (late.set(), stop_all(others)))
    with tempfile.TemporaryFile() as log:
        try:
            proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if on_line else log, stderr=log if on_line else subprocess.STDOUT, start_new_session=True)
            timer.start()
            for line in proc.stdout if on_line else ():
                if on_line(line):
                    break
            else:
                proc.wait()
        finally:
            timer.cancel()
            if timer.ident:
                timer.join()                                # or it could stop what is started next
            stop_all(others)
            if proc:
                proc.wait()
                if proc.stdout:
                    proc.stdout.close()
        log.seek(max(0, log.seek(0, os.SEEK_END) - 200_000))
        return proc.returncode, late.is_set(), log.read().decode("utf-8", "replace")


def not_copied(root: Path) -> dict[str, tuple]:
    """What compare.read_project leaves out: links, permissions, large and special files. {path: what it is}"""
    out = {}
    for folder, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if d not in c.SKIP]
        for path in (Path(folder) / n for n in (*dirs, *files)):
            info, name = path.lstat(), path.relative_to(root).as_posix()
            if stat.S_ISLNK(info.st_mode):
                out[name] = ("link", os.readlink(path))
            elif stat.S_ISREG(info.st_mode):
                big = info.st_size > c.MAX_FILE
                out[name] = ("file", info.st_mode & 0o777, big, (info.st_size, info.st_mtime_ns) if big else None)
            elif not stat.S_ISDIR(info.st_mode):
                out[name] = ("special", info.st_mode)
    return out


def missed(before: dict[str, tuple], now: dict[str, tuple]) -> list[str]:
    """The changed paths that no comparison of ours can see. An ordinary new or deleted file is seen."""
    plain = lambda x: x is None or x[0] == "file" and not x[2] and not x[1] & 0o111  # noqa: E731
    return sorted(p for p in before.keys() | now.keys() if before.get(p) != now.get(p) and not (plain(before.get(p)) and plain(now.get(p)) and None in (before.get(p), now.get(p))))


class Pi:
    """One conversation with stock Pi, continued with --continue. Counts turns and generated tokens and stops Pi between two turns at the limit."""

    def __init__(self, command: list[str], sessions: Path, limits: dict[str, int]):
        self.command, self.sessions, self.limits = command, sessions, dict(limits)
        self.turns = self.read = self.tokens = 0
        self.started = self.cut = self.late = False
        self.last: dict = {}
        self.code: int | None = None
        self.log = ""

    def say(self, text: str, cwd: Path, env: dict[str, str], seconds: float) -> str:
        """Sends one message and returns what the model wrote."""
        said, self.last, self.cut = [], {}, False
        if self.turns >= self.limits["turns"] or self.tokens >= self.limits["tokens"]:
            self.cut = True
            return ""

        def on_line(line: bytes) -> bool:
            try:
                event = json.loads(line)
            except ValueError:
                return False
            message = event.get("message") or {}
            if message.get("role") == "assistant" and event["type"] == "message_end":
                use = message.get("usage") or {}
                self.turns += 1
                self.tokens += use.get("output") or 0
                self.read += sum(use.get(k) or 0 for k in ("input", "cacheRead", "cacheWrite"))
                self.last = message
                said.extend(x.get("text", "") for x in message.get("content") or [] if x.get("type") == "text")
            if event["type"] == "turn_end" and message.get("stopReason") == "toolUse":
                self.cut = self.turns >= self.limits["turns"] or self.tokens >= self.limits["tokens"]
            return self.cut
        argv = [*self.command, "--mode", "json", "--session-dir", str(self.sessions), *(["--continue"] if self.started else []), "--print", "--", c.printable(text)]
        self.code, self.late, self.log = run_group(argv, cwd, env, seconds, on_line)
        self.started = True
        return "\n".join(said)

    @property
    def done(self) -> bool:
        """The model ended by itself: no limit, no error, no cut-off reply."""
        return self.code == 0 and not self.cut and not self.late and self.last.get("stopReason") == "stop"

    @property
    def failed(self) -> str | None:
        """Why this conversation says nothing: the clock or the model's server, not the model."""
        if self.late:
            return "it ran out of time"
        if not self.cut and (self.code != 0 or self.last.get("stopReason") not in ("stop", "length", "toolUse")):
            return "Pi or the model's server failed: " + (self.last.get("errorMessage") or self.log.strip()[-300:] or f"exit code {self.code}")
        return None

    def spent(self) -> dict[str, int]:
        return {"turns": self.turns, "tokens_read": self.read, "tokens_written": self.tokens}


class Check:
    def __init__(self, task: str, project: Path, pi: list[str], work: Path, sessions: Path, deadline: float):
        self.task, self.project, self.deadline = task, project, deadline
        self.work, self.home = work / "review", work / "home"
        (self.home / "tmp").mkdir(parents=True)
        self.author = Pi(pi, sessions, AUTHOR)              # not next to the checker's folder: it should not come across it
        self.checker = Pi([*pi, "--no-extensions", "--no-skills", "--no-context-files"], work / "checker", CHECKER)
        self.before, self.before_rest = c.read_project(project), not_copied(project)
        self.not_installed = False
        self.installed: set[str] = set()                    # the dependency files that both versions were really installed from
        self.report: dict = {"result": None, "why": "", "probes": [], "messages": [], "changes": [], "spent": {}}

    def left(self) -> float:
        return self.deadline - time.monotonic()

    def _pi_env(self, folder: Path) -> dict[str, str]:
        return {**os.environ, "APP_DIR": str(folder), "PYTHONPATH": str(folder)}

    # -- the runs, which decide
    def _fresh(self, now: dict[str, bytes]) -> None:
        """before/ and project/ from this program's own copies: what the checker did to its copies is gone. probes/ stays."""
        self.work.mkdir(parents=True, exist_ok=True)
        for name, files in (("project", now), ("before", self.before)):
            d = self.work / name
            d.unlink() if d.is_symlink() else shutil.rmtree(d, ignore_errors=True)
            d.mkdir()
            c.write_project(d, files)
        self._install(now)

    def _install(self, now: dict[str, bytes]) -> None:
        """Each version gets its own packages, in its own .venv. If that fails for one whose dependencies changed, there is nothing to compare."""
        moved = self._moved(now)
        if "uv.lock" in self.before and "uv.lock" in now:
            covers, steps = {"uv.lock", "pyproject.toml"}, [["uv", "sync", "-q"]]
        elif moved and "requirements.txt" in self.before and "requirements.txt" in now:
            covers, steps = {"requirements.txt"}, [["uv", "venv", "-q"], ["uv", "pip", "install", "-q", "-r", "requirements.txt"]]
        else:
            return
        for side in ("before", "project"):
            env = {**self._env(self.work / side), **{k: v for k, v in os.environ.items() if k.startswith("UV_")}}      # your package index
            for step in steps:
                try:
                    code, late, tail = run_group(step, self.work / side, env, min(INSTALL_SEC, max(1.0, self.left())))
                except FileNotFoundError:
                    code, late, tail = None, False, "uv is not installed"
                if late or code != 0:
                    if moved:
                        raise NotChecked(f"the {'old' if side == 'before' else 'new'} version could not be installed ({' '.join(step)}): {c.printable(tail).strip()[-300:]}")
                    self.not_installed = True
                    return                                  # the same dependencies on both sides: the scripts run with what the machine has
        self.installed = covers

    def _all_seen(self) -> None:
        if unseen := missed(self.before_rest, not_copied(self.project)):
            raise NotChecked(f"links, permissions and files over 1 MB are not compared, and these changed: {', '.join(unseen[:5])}")

    def _moved(self, now: dict[str, bytes]) -> set[str]:
        return {p for p in c.changed(self.before, now) if c.DEPENDENCY_FILE.search(p) or MORE_DEPENDENCIES.search(p)}

    def _env(self, folder: Path) -> dict[str, str]:
        """For the scripts: no keys of yours, and a HOME of their own."""
        path = f"{folder / '.venv' / 'bin'}:{os.environ.get('PATH', os.defpath)}"        # python3 is the version's own, if it was installed
        return {**{k: os.environ[k] for k in PASSED_ON if k in os.environ}, "PATH": path, "HOME": str(self.home), "TMPDIR": str(self.home / "tmp"), "APP_DIR": str(folder), "PYTHONPATH": str(folder)}

    def _once(self, probe: dict, side: str) -> str | None:
        """What it printed; None if it crashed or ran out of time."""
        folder = self.work / side
        code, late, out = run_group(["bash", "-c", RUN_PROBE, "probe", f"../probes/{probe['name']}"], folder, self._env(folder), PROBE_SEC)
        return None if late or code != 0 else c.printable(out.replace(str(folder), ".")).strip()

    def run_probes(self, probes: list[dict], now: dict[str, bytes], round_: int) -> list[dict]:
        self._fresh(now)
        moved = c.Noise(self.before, now).moved_names
        noise = c.Noise(self.before, now, c.package_lines(self.work / "before", moved) | c.package_lines(self.work / "project", moved))
        shutil.rmtree(self.work / "probes", ignore_errors=True)
        (self.work / "probes").mkdir()
        out = []
        for p in probes:
            r = {**p, "round": round_, "command": f"bash ../probes/{p['name']}", "result": c.NOT_PROJECT, "before": None, "now": None, "sha": [None, None], "excused_by": None, "excused_in": None}
            out.append(r)
            if not c.uses_project(p["script"], {**self.before, **now}):
                continue
            if self.left() <= 0:                            # half a comparison is none
                r["result"], r["no_time"] = c.NOT_SHOWN, True
                continue
            (self.work / "probes" / p["name"]).write_text(p["script"], encoding="utf-8")
            old, new = [self._once(p, "before")], [self._once(p, "project")]
            if old != new:                                  # once more each: a difference has to be the version's, not chance
                old.append(self._once(p, "before"))
                new.append(self._once(p, "project"))
            r["result"], was, is_ = c.judge(old, new, noise)
            r["before"], r["now"] = (None if x is None else c._clip(x, KEEP_OUTPUT) for x in (old[0], new[0]))
            r["sha"] = [None if x is None else hashlib.sha256(x.encode()).hexdigest()[:16] for x in (was, is_)]
            if (was, is_) != (old[0], new[0]):
                r["before_compared"], r["now_compared"] = was, is_
            if r["result"] == c.CRASHES:
                folder = self.work / "project"
                _, late, tail = run_group(["bash", f"../probes/{p['name']}"], folder, self._env(folder), PROBE_SEC)
                r["error"] = c.printable(tail.replace(str(folder), ".")).strip()[-600:] + (f"\n(no end after {PROBE_SEC} seconds)" if late else "")
        self.report["probes"] += out
        return out

    # -- the second conversation
    def _talk(self, text: str, turns: int, tokens: int) -> str:
        self.checker.limits = {"turns": turns, "tokens": tokens}
        said = self.checker.say(text, self.work, self._pi_env(self.work / "project"), min(CHECKER_SEC, max(1.0, self.left())))
        if self.checker.failed:
            raise NotChecked(f"the second model could not work: {self.checker.failed}")
        return said

    def ask_for_probes(self, now: dict[str, bytes], task: str) -> list[dict]:
        self._fresh(now)
        (self.work / "probes").mkdir()
        (self.work / "compare.sh").write_text(COMPARE, encoding="utf-8")
        files, everything = sorted(now), {**self.before, **now}
        listed = "\n".join(files[:MAX_LISTED]) + (f"\n... and {len(files) - MAX_LISTED} more" if len(files) > MAX_LISTED else "")
        text = PROMPT.format(work=self.work, max_probes=c.MAX_PROBES, task=task.strip(), diff=c.project_diff(self.before, now), files=listed)
        most, tokens = CHECKER["turns"] - KEPT_BACK["turns"], CHECKER["tokens"] - KEPT_BACK["tokens"]
        read = lambda: c.read_probes(self.work / "probes")  # noqa: E731
        useful = lambda: [p for p in read() if c.uses_project(p["script"], everything)]  # noqa: E731
        for _ in range(8):
            used = self.checker.turns
            self._talk(text, most if useful() else min(most, used + STAGE), tokens)
            good = useful()
            if self.checker.turns in (used, most) or self.checker.tokens >= tokens or self.left() <= 0 or (good and not self.checker.cut):
                break
            text = (GO_ON.format(scripts="1 script" if len(good) == 1 else f"{len(good)} scripts") if good else
                    NO_SCRIPT.format(why="the ones in `probes/` do not use the project's own code" if read() else "`probes/` is empty"))
        return read()

    def ask_if_asked_for(self, results: list[dict], task: str) -> None:
        """Lets the checker excuse a difference with a line, and looks the line up. A number without an answer is asked for once more."""
        open_ = [r for r in results if r["result"] in c.HEAD]
        if not open_:
            return
        turns, tokens = min(CHECKER["turns"], self.checker.turns + KEPT_BACK["turns"]), min(CHECKER["tokens"], self.checker.tokens + KEPT_BACK["tokens"])
        text, said = ASK.format(items="\n\n".join(c.show(r, i, script=False) for i, r in enumerate(open_, 1))), {}
        for most in (turns - 2, turns):
            said = {**c.answers(self._talk(text, most, tokens)), **said}
            missing = [str(i) for i in range(1, len(open_) + 1) if i not in said]
            if not missing:
                break
            text = ASK_AGAIN.format(numbers=", ".join(missing))
        sources = {"the task": task, **{p: c._text(d) for p, d in self.before.items() if b"\0" not in d and not p.endswith("uv.lock")}}
        for i, r in enumerate(open_, 1):
            r["answer"] = said.get(i, "(no answer)") or "not asked for"
            if where := c.quote_found(said.get(i), sources):
                r["excused_by"], r["excused_in"] = said[i][:300], where

    # -- the whole of it
    def run(self) -> dict:
        try:
            self._run()
        except NotChecked as e:
            self._end("not checked", str(e))
        except (Exception, KeyboardInterrupt) as e:         # whatever went wrong here, it is no result about the project
            self._end("not checked", f"the check itself failed: {type(e).__name__}: {e}")
        self.report["spent"] = {"author": self.author.spent(), "checker": self.checker.spent()}
        return self.report

    def _end(self, result: str, why: str) -> None:
        self.report["result"], self.report["why"] = result, why

    def _run(self) -> None:
        env = self._pi_env(self.project)
        self.author.say(self.task, self.project, env, self.left())
        now = c.read_project(self.project)
        self.report["changes"].append(c.project_diff(self.before, now))
        if not self.author.done:
            return self._end("author did not finish", self.author.failed or "it reached its limit of turns or tokens, or its last reply was cut off")
        if all(p.endswith(".md") for p in c.changed(self.before, now)):
            self._all_seen()
            return self._end("nothing to check", "no file changed, apart from Markdown")
        theirs = self.task.replace(str(self.project), str(self.work / "project"))       # the checker works on the copy
        probes = self.ask_for_probes(now, theirs)
        results = self.run_probes(probes, now, 1)
        self.ask_if_asked_for(results, theirs)
        excused = {(r["name"], *r["sha"]): (r["excused_by"], r["excused_in"]) for r in results if r["excused_by"]}

        def unexplained() -> list[dict]:                    # the same difference as before stays excused; another one is not
            for r in results:
                r["excused_by"], r["excused_in"] = excused.get((r["name"], *r["sha"]), (None, None))
            return [r for r in results if r["result"] in c.HEAD and not r["excused_by"]]

        for round_ in range(1, MAX_ROUNDS + 1):
            bad = unexplained()
            if c.read_project(self.project) != now:
                raise NotChecked("the project was changed by somebody else during the check; look at it before you use it")
            if not bad or self.left() <= 0:
                break
            same, silent = sum(r["result"] == c.SAME for r in results), [r["about"] for r in results if r["result"] == c.NOT_SHOWN]
            counted = sum(r["result"] in (*c.SHOWN, c.NOT_SHOWN) for r in results)
            what = f"{same} of {counted} scripts gave the same results. " + ("After your last change these still did not:" if round_ > 1 else "These did not:")
            items = "\n\n".join(c.show(r, i, script=True) for i, r in enumerate(bad, 1)) + ("\n\nNothing could be shown about: " + "; ".join(silent) + "." if silent else "")
            message = c.printable(FEEDBACK.format(what=what, items=items))
            self.report["messages"].append(message)
            self.author.say(message, self.project, env, max(1.0, self.left()))
            after = c.read_project(self.project)
            if after == now:
                break                                       # it leaves the difference as it is
            now = after
            self.report["changes"].append(c.project_diff(self.before, now))
            results = self.run_probes(probes, now, round_ + 1)
            if not self.author.done:
                break
        bad = unexplained()
        if bad:
            return self._end("differences left", f"{len(bad)} of {len(results)} scripts still show a difference that no line asks for")
        if not any(r["result"] in c.SHOWN for r in results):
            return self._end("not checked", "no script was written" if not probes else "no script showed anything about the project")
        if self.report["messages"] and not self.author.done:
            return self._end("author did not finish", self.author.failed or "it reached its limit during the repair")
        # "no difference" needs every comparison that was once possible, of versions that were really installed, and of all that changed
        shown = {p["name"] for p in self.report["probes"] if p["result"] in c.SHOWN}
        if any(r.get("no_time") for r in results):
            raise NotChecked("the time ran out before every script had run")
        if lost := [r["name"] for r in results if r["name"] in shown and r["result"] not in c.SHOWN]:
            raise NotChecked(f"after the repair these scripts could not be compared any more: {', '.join(lost)}")
        if left_out := sorted(self._moved(now) - self.installed):
            raise NotChecked(f"dependencies changed, but the two versions were not installed from: {', '.join(left_out[:5])}")
        self._all_seen()
        silent, excused_now = sum(r["result"] not in c.SHOWN for r in results), sum(bool(r["excused_by"]) for r in results)
        notes = [f"{silent} of {len(results)} scripts could not be compared"] * bool(silent) + [f"{excused_now} counted as asked for: read the quoted lines"] * bool(excused_now)
        notes += ["uv could not install the project: the scripts ran with this machine's packages"] * self.not_installed
        self._end("no unexplained difference", "; ".join(notes))


class NotChecked(Exception):
    pass


def render(report: dict) -> str:
    """The evidence for a person: every script, what it printed in both versions, and what became of it."""
    out = [f"# Auto-verify: {report['result']}", report["why"], f"Sent back to the author: {len(report['messages'])} times. Spent: {json.dumps(report['spent'])}"]
    for r in report["probes"]:
        shown = r["result"] in c.SHOWN
        out.append(f"## Round {r['round']}, {r['name']}: {r['result'] if shown else 'NOT CHECKED (' + r['result'] + ')'}\n\n{r['about']}")
        if r["excused_by"]:
            out.append(f"Counted as asked for, because {r['excused_in']} says: \"{r['excused_by']}\"")
        for title, text in (("Command, run in each version's folder", r["command"]), ("Script", r["script"]), ("Old output", r["before"]), ("New output", r["now"]), ("Error now", r.get("error"))):
            if text is not None or title in ("Old output", "New output"):
                body = "(none: it crashed, ran out of time or was not run)" if text is None else text.rstrip()
                out.append(f"{title}:\n\n" + "\n".join("    " + x for x in body.splitlines()))
    return "\n\n".join(x for x in out if x) + "\n"


def save(report: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "evidence.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    (out / "evidence.md").write_text(render(report), encoding="utf-8")
    for i, text in enumerate(report["messages"], 1):
        (out / f"sent-back-{i}.txt").write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--task", type=Path, required=True, help="a text file with the task")
    ap.add_argument("--project", type=Path, required=True, help="the project's folder; the author changes it in place")
    ap.add_argument("--out", type=Path, required=True, help="a new folder for the evidence, outside the project")
    ap.add_argument("--task-folder", help="the folder the task's text calls the project, for example /app")
    ap.add_argument("--max-minutes", type=float, default=60)
    ap.add_argument("pi_args", nargs="*", help="after --: what Pi needs, for example --provider NAME --model ID")
    a = ap.parse_args(argv)
    project, out = a.project.resolve(), a.out.resolve()
    if not project.is_dir() or out.exists() or out.is_relative_to(project):
        ap.error("--project must be a folder, and --out a new folder outside it")
    report: dict = {"result": "not checked", "why": "", "probes": [], "messages": [], "changes": [], "spent": {}}

    def stop(*_):                                           # stops the models too, and still saves the evidence
        for sig in handlers:
            signal.signal(sig, signal.SIG_IGN)
        raise KeyboardInterrupt("stopped from outside")
    handlers = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
    try:
        task = a.task.read_text(encoding="utf-8")
        if a.task_folder:
            task = task.replace(a.task_folder, str(project))
        with tempfile.TemporaryDirectory(prefix="work-", ignore_cleanup_errors=True) as tmp, tempfile.TemporaryDirectory(prefix="session-", ignore_cleanup_errors=True) as sessions:
            report = Check(task, project, [os.environ.get("PI_BIN", "pi"), *a.pi_args], Path(tmp).resolve(), Path(sessions), time.monotonic() + a.max_minutes * 60).run()
    except (Exception, KeyboardInterrupt) as e:
        report.update(result="not checked", why=f"the check itself failed: {type(e).__name__}: {e}")
    finally:
        for sig, old in handlers.items():
            signal.signal(sig, old)
    try:
        save(report, out)
    except Exception as e:
        print(f"auto-verify: not checked (the evidence could not be saved: {e})")
        return EXIT["not checked"]
    print(f"auto-verify: {report['result']}" + (f" ({report['why']})" if report["why"] else "") + f"\nEvidence: {out / 'evidence.md'}")
    return EXIT[report["result"]]


if __name__ == "__main__":
    sys.exit(main())
