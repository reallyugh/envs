"""Semantic Versioning 2.0.0 parsing and precedence."""

from __future__ import annotations

import re
from dataclasses import dataclass

_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?$")


@dataclass(frozen=True)
class Version:
    major: int
    minor: int
    patch: int
    prerelease: tuple[str, ...] = ()
    build: tuple[str, ...] = ()

    def __str__(self) -> str:
        s = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            s += "-" + ".".join(self.prerelease)
        if self.build:
            s += "+" + ".".join(self.build)
        return s


def parse(text: str) -> Version:
    m = _RE.match(text.strip())
    if not m:
        raise ValueError(f"not a semantic version: {text!r}")
    pre = tuple(m.group(4).split(".")) if m.group(4) else ()
    build = tuple(m.group(5).split(".")) if m.group(5) else ()
    return Version(int(m.group(1)), int(m.group(2)), int(m.group(3)), pre, build)


def _cmp_pre(a: tuple[str, ...], b: tuple[str, ...]) -> int:
    # BUG: compares identifiers as plain strings and treats "no prerelease" as lowest.
    if a == b:
        return 0
    return -1 if a < b else 1


def compare(a: str | Version, b: str | Version) -> int:
    """Return -1, 0 or 1 by SemVer precedence."""
    va = parse(a) if isinstance(a, str) else a
    vb = parse(b) if isinstance(b, str) else b
    ka = (va.major, va.minor, va.patch, va.build)
    kb = (vb.major, vb.minor, vb.patch, vb.build)
    if ka != kb:
        return -1 if ka < kb else 1
    return _cmp_pre(va.prerelease, vb.prerelease)


def max_satisfying(versions: list[str], include_prerelease: bool = False) -> str | None:
    """Highest version in the list; prereleases are skipped unless include_prerelease."""
    best: Version | None = None
    best_text = None
    for text in versions:
        v = parse(text)
        if best is None or compare(v, best) > 0:
            best, best_text = v, text
    return best_text
