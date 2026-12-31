"""What decides in auto-verify: programs compare what a script printed in the old and in the new version of a project. No model is called here."""
from __future__ import annotations

import difflib
import os
import re
import stat
from pathlib import Path

MAX_PROBES, MAX_SCRIPT, MAX_OUTPUT, MAX_DIFF = 10, 3000, 1500, 12000
MIN_QUOTE = 12                                                  # characters of a line that excuses a difference
SKIP = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
MAX_FILE = 1024 * 1024
SAME, DIFFERENT, CRASHES, ONLY_NOW, NOT_SHOWN = "same", "different", "crashes now", "ran only now", "not shown"
VERSIONS_ONLY, NOT_PROJECT = "versions only", "does not use the project"      # these two say nothing about the project, like "not shown"
SHOWN = (SAME, DIFFERENT, CRASHES, ONLY_NOW)
HEAD = {DIFFERENT: "Gives other results than before", CRASHES: "Worked before and breaks now", ONLY_NOW: "Did not run before, runs now"}


def _read(path: Path, limit: int) -> bytes | None:
    """A regular file up to `limit` bytes, never through a link; None otherwise."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as fh:
        info = os.fstat(fd)
        return fh.read() if stat.S_ISREG(info.st_mode) and info.st_size <= limit else None


def read_project(root: Path) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for folder, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not (Path(folder) / d).is_symlink())
        for name in sorted(files):
            data = _read(Path(folder) / name, MAX_FILE)
            if data is not None:
                out[(Path(folder) / name).relative_to(root).as_posix()] = data
    return out


def write_project(root: Path, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def changed(before: dict, now: dict) -> list[str]:
    return sorted(p for p in before.keys() | now.keys() if before.get(p) != now.get(p))


def _text(data: bytes | None) -> str:
    return (data or b"").decode("utf-8", "replace")


def _versions(data: bytes | None) -> dict[str, str]:
    return dict(re.findall(r'^\[\[package\]\]\nname = "([^"]+)"\nversion = "([^"]+)"', _text(data), re.M))


def project_diff(before: dict, now: dict) -> str:
    """The change as a person would read it; a lock file as the versions that moved."""
    out, used = [], 0
    for path in changed(before, now):
        old, new = before.get(path), now.get(path)
        what = "new file" if old is None else "deleted" if new is None else "changed"
        if b"\0" in (old or b"") + (new or b""):
            out.append(f"--- {path} ({what}; not a text file, {len(new or b'')} bytes)")
            continue
        if path.endswith("uv.lock"):
            a, b = _versions(old), _versions(new)
            text = "\n".join(f"{n} {a.get(n, '(not there)')} -> {b.get(n, '(removed)')}" for n in sorted(a.keys() | b.keys()) if a.get(n) != b.get(n))
        else:
            text = "\n".join(list(difflib.unified_diff(_text(old).splitlines(), _text(new).splitlines(), lineterm="", n=2))[2:])
        if used + len(text) > MAX_DIFF:
            out.append(f"--- {path} ({what}; too long to show: compare before/{path} and project/{path})")
        else:
            used += len(text)
            out.append(f"--- {path} ({what})\n{text}")
    return "\n".join(out)


def read_probes(folder: Path) -> list[dict[str, str]]:
    names = sorted((p.name for p in folder.glob("*.sh")), key=lambda n: (len(n), n))[:MAX_PROBES] if folder.is_dir() and not folder.is_symlink() else []
    out = []
    for name in names:
        data = _read(folder / name, 64 * 1024)
        if data is not None:
            about = re.search(r"^#\s*about:\s*(.+)$", _text(data), re.M | re.I)
            out.append({"name": name, "about": about.group(1).strip()[:300] if about else name, "script": _text(data)})
    return out


def printable(text: str) -> str:
    """Control characters spelled out (\\x00): what a probe prints is shown to a model, and a zero byte cannot even be passed on."""
    return re.sub(r"[^\t\n\x20-\x7e\xa0-\ud7ff\ue000-\U0010ffff]", lambda m: f"\\x{ord(m.group()):02x}", text)

_NUMBER = re.compile(r"(?<![\w.'\"])-?\d+(?:\.\d+)?(?:e[+-]?\d+)?(?![\w'\"]|\.\w)")


def same_numbers(text: str) -> str:
    """The text with numbers in one spelling: 2.0 as 2, and no more than 12 digits, so that 33.333333333333336 and 33.33333333333333 are one value.
    A number inside quotes is text and stays as it is."""
    def one(m):
        n = m.group()
        if re.fullmatch(r"-?\d+\.0+", n):
            return n.split(".")[0]
        return f"{float(n):.12g}" if len(re.sub(r"e.*|\D", "", n)) > 12 else n
    return _NUMBER.sub(one, text)

DEPENDENCY_FILE = re.compile(r"(^|/)(pyproject\.toml|uv\.lock|poetry\.lock|Pipfile(\.lock)?|setup\.cfg|(requirements|constraints)[^/]*\.(txt|in)|package(-lock)?\.json|go\.(mod|sum)|Cargo\.(toml|lock))$")
_strip = lambda line: line.strip().strip(",;").strip()  # noqa: E731


class Noise:
    """Takes out of a printed text what only says which packages are installed. Built from the two versions' own dependency files, not from a list of ours."""

    def __init__(self, before: dict[str, bytes], now: dict[str, bytes], package_lines: set[str] = frozenset()):
        a, b = ({n: v for p, d in side.items() if p.endswith("uv.lock") for n, v in _versions(d).items()} for side in (before, now))
        names = sorted({n for n in a.keys() | b.keys()}, key=len, reverse=True)
        self.moved = {v for n in a.keys() | b.keys() if a.get(n) != b.get(n) for v in (a.get(n), b.get(n)) if v}
        self.moved_names = {n for n in a.keys() | b.keys() if a.get(n) != b.get(n)}
        self.lines = {_strip(x) for side in (before, now) for p, d in side.items() if DEPENDENCY_FILE.search(p) for x in _text(d).splitlines() if len(_strip(x)) >= 4}
        self.package_lines = package_lines
        any_name = "|".join(re.escape(n).replace(r"\-", "[-_.]") for n in names)
        self.requirement = re.compile(rf"(?<![\w.-])({any_name})(?:\[[\w, -]*\])?\s*(?:===?|~=|[<>!]=?|@)\s*v?\d[\w.*+!-]*(?:\s*,\s*[<>=!~]+\s*v?\d[\w.*+!-]*)*", re.I) if names else None
        self.name = re.compile(rf"(?<![\w.-])(?:{any_name})(?![\w-])|\bversions?\b|__version__", re.I) if names else None
        self.version = re.compile("(?<![\\w.])v?(?:" + "|".join(re.escape(v) for v in sorted(self.moved, key=len, reverse=True)) + r")(?![\w]|\.\d)") if self.moved else None

    def clean(self, text: str) -> tuple[str, bool]:
        """(the text without it, whether anything of the project is left in it)."""
        out, left = [], False
        for line in text.splitlines():
            if _strip(line) in self.lines or (len(_strip(line)) >= 12 and _strip(line) in self.package_lines):
                continue
            new = re.sub(r"[^\s'\"]*(?:\.venv|site-packages)/[^\s'\"]*(?:([\"'],) line \d+)?", "<a package's file>", line)
            new = re.sub(r"\bat 0x[0-9a-f]+", "at <address>", new)
            if self.requirement:
                new = self.requirement.sub(r"\1 <version>", new)
            if self.version:               # 1.4 can be a result: a short version counts only where the line speaks of a package or a version
                named = bool(self.name and self.name.search(line))
                new = self.version.sub(lambda m: "<version>" if named or m.group().count(".") >= 2 else m.group(), new)
            out.append(new)
            left |= bool(new.strip()) and "<version>" not in new and "<a package's file>" not in new
        return "\n".join(out).strip(), left


def package_lines(root: Path, names: set[str], limit: int = 200_000) -> set[str]:
    """The source lines of these installed packages in a project's .venv: printing them shows the package, not the project."""
    want, out = {re.sub(r"[-_.]+", "_", n).lower() for n in names}, set()
    for info in sorted(root.glob(".venv/lib/python*/site-packages/*.dist-info")):
        if re.sub(r"[-_.]+", "_", info.name.rsplit("-", 1)[0].removesuffix(".dist-info").split("-")[0]).lower() not in want:
            continue
        for row in _text(_read(info / "RECORD", MAX_FILE)).splitlines():
            rel = row.split(",")[0]
            if rel.endswith(".py") and ".." not in rel and not rel.startswith("/") and len(out) < limit:
                out.update(x for line in _text(_read(info.parent / rel, MAX_FILE)).splitlines() if len(x := _strip(line)) >= 12)
    return out


def uses_project(script: str, files: dict[str, bytes]) -> bool:
    """Whether a script names anything of the project's own: a module, a folder, a file or a command, apart from its dependency files. Generous: only a script
    that names nothing at all is left out."""
    names = set()
    for path, data in files.items():
        if path.endswith("pyproject.toml") and (m := re.search(r"^\[project\.scripts\]\n((?:[^\[\n].*\n?|\n)*)", _text(data), re.M)):
            names |= set(re.findall(r"^\s*[\"']?([\w.-]+)[\"']?\s*=", m.group(1), re.M))
        if DEPENDENCY_FILE.search(path) or path.startswith("."):
            continue
        parts = path.split("/")
        names |= {*parts, parts[-1].rsplit(".", 1)[0]} - {"__init__", "__init__.py"}
    code = "\n".join(x for x in script.splitlines() if not x.lstrip().startswith("#"))
    return "*.py" in code or any(re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", code) for n in names if n)


def compare(old: list[str | None], new: list[str | None]) -> str:
    """The verdict on one probe from what it printed in each version (None: it crashed or ran out of time), each run once or twice. Nothing else counts."""
    old, new = ([None if x is None else same_numbers(x) for x in side] for side in (old, new))
    if len(set(old)) > 1 or len(set(new)) > 1:
        return NOT_SHOWN                                       # not the same twice on one version: says nothing about the change
    a, b = old[0], new[0]
    if a is None:
        return NOT_SHOWN if not b else ONLY_NOW
    if b is None:
        return CRASHES
    if not a and not b:
        return NOT_SHOWN                                       # printed nothing
    return SAME if a == b else DIFFERENT


def judge(old: list[str | None], new: list[str | None], noise: Noise) -> tuple[str, str | None, str | None]:
    """compare() without the noise: (the verdict, what was compared in the old version, in the new one)."""
    clean = [[None if x is None else noise.clean(x) for x in side] for side in (old, new)]
    texts = [[None if x is None else x[0] for x in side] for side in clean]
    result = compare(*texts)
    both = clean[0][0] is not None and clean[1][0] is not None
    if both and result in (SAME, NOT_SHOWN) and texts[0][0] == texts[1][0] and not clean[0][0][1] and (old[0] or new[0]):
        result = VERSIONS_ONLY
    return result, texts[0][0], texts[1][0]


def answers(reply: str) -> dict[int, str | None]:
    """{number: the quoted line, or None for "not asked for"}."""
    out: dict[int, str | None] = {}
    for m in re.finditer(r"^[ \t*`\[-]*(\d+)[\]*` \t.:)]*(NOT[ \t]+)?ASKED FOR\b[*`: \t]*(.*)$", reply, re.M | re.I):
        line = m.group(3).strip().strip("\"'`“”").strip()
        out[int(m.group(1))] = None if m.group(2) else line
    return out

_norm = lambda s: re.sub(r"[\s`*_\"'“”]+", " ", s).strip().lower()  # noqa: E731


def quote_found(line: str | None, sources: dict[str, str]) -> str | None:
    """Where the quoted line stands, among the task's text and the project's files as they were before the author touched them."""
    want = _norm(line or "")
    return next((name for name, text in sources.items() if want in _norm(text)), None) if len(want) >= MIN_QUOTE else None


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit // 2] + f"\n... [{len(text) - limit} characters left out] ...\n" + text[-limit // 2:]


def show(r: dict, number: int, script: bool) -> str:
    """One finding: only the lines that differ when both ran."""
    old, new = ((r.get(f"{k}_compared", r[k]) or "").splitlines() for k in ("before", "now"))      # without version numbers and the like
    if r["result"] == DIFFERENT:
        lines = [x for x in difflib.unified_diff(old, new, lineterm="", n=0) if not x.startswith(("---", "+++", "@@"))]
        body = "\n".join(f"before: {x[1:]}" if x[0] == "-" else f"now:    {x[1:]}" for x in lines)
    elif r["result"] == CRASHES:
        body = "before:\n" + "\n".join(old) + "\nnow: it stopped with an error\n" + r.get("error", "")
    else:
        body = "now:\n" + "\n".join(new)
    out = f"[{number}] {HEAD[r['result']]}: {r['about']}\n{_clip(body, MAX_OUTPUT)}"
    return out + (f"\nThe script, run inside the project folder:\n```\n{_clip(r['script'], MAX_SCRIPT)}\n```" if script else "")
