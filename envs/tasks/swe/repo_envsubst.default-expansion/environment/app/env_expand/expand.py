"""Expand shell-style variable references in config templates."""

from __future__ import annotations

import re
from typing import Mapping

_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(:?-)?([^}]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")


class UnsetVariableError(KeyError):
    pass


def expand(template: str, env: Mapping[str, str], strict: bool = False) -> str:
    def sub(m: re.Match) -> str:
        name = m.group(1) or m.group(4)
        op, default = m.group(2), m.group(3)
        if op:
            return env.get(name) or default
        return env[name]

    return _REF.sub(sub, template)
