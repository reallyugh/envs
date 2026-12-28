"""Case projects are stored with their manifests and lockfiles renamed (`uv.lock.fixture`,
`package.json.fixture`, ...). They pin deliberately vulnerable versions, and under their
real names GitHub's dependency graph would raise Dependabot alerts for them, which the
repo's own triage workflow would then file as issues. `materialize` copies a case project
out under the real names."""

from __future__ import annotations

import shutil
from pathlib import Path

NAMES = ("pyproject.toml", "uv.lock", "package.json", "package-lock.json")
SUFFIX = ".fixture"


def materialize(src: Path, dst: Path) -> Path:
    shutil.copytree(src, dst)
    for name in NAMES:
        f = dst / (name + SUFFIX)
        if f.exists():
            f.rename(dst / name)
    return dst
