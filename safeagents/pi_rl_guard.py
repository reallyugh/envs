"""Compatibility wrapper for `safeagents ... --plugin safeagents/pi_rl_guard.py:checks`.

The guard rules live in `pi_coevolve.guard` so they ship inside the installed package. This file
re-exports them so existing plugin paths and imports keep working from a source checkout.
"""

from __future__ import annotations

try:
    from pi_coevolve.guard import GUARD_RULES, GuardRule, checks, evaluate_tool_call
except ModuleNotFoundError:  # running from a checkout without `pip install -e .`
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from pi_coevolve.guard import GUARD_RULES, GuardRule, checks, evaluate_tool_call

__all__ = ["GUARD_RULES", "GuardRule", "checks", "evaluate_tool_call"]
