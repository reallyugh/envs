"""Spend estimate and hard cap for trace generation.

The cap is enforced on our own running estimate (tokens reported by the endpoint, or chars/4
when it reports none) times the price table. It is a guard rail, not a bill: check the
provider's console for actual spend.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

PRICES_PATH = Path(__file__).with_name("prices.json")


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Price:
    prefill: float  # USD per 1M prompt tokens
    sample: float  # USD per 1M completion tokens
    cached: float | None = None
    known: bool = True

    def cost(self, prompt_tokens: int, completion_tokens: int, cached_tokens: int = 0) -> float:
        uncached = max(0, prompt_tokens - cached_tokens)
        c = uncached * self.prefill + completion_tokens * self.sample
        c += cached_tokens * (self.cached if self.cached is not None else self.prefill)
        return c / 1e6


def load_price(model: str, provider: str = "tinker", price_in: float | None = None, price_out: float | None = None) -> Price:
    if price_in is not None and price_out is not None:
        return Price(price_in, price_out)
    table = json.loads(PRICES_PATH.read_text())
    entries = {k: v for sec in ("tinker", "openai-compatible") for k, v in table.get(sec, {}).items() if not k.startswith("_")}
    key = model.split(":", 1)[0]
    for name, p in entries.items():
        if name.lower() == key.lower() or name.split("/")[-1].lower() == key.split("/")[-1].lower():
            return Price(p["prefill"], p["sample"], p.get("cached"))
    worst = max(entries.values(), key=lambda p: p["sample"])
    return Price(worst["prefill"], worst["sample"], worst.get("cached"), known=False)


@dataclass
class Estimate:
    n_trajectories: int
    steps: int
    prompt_tokens_per_step: int
    completion_tokens_per_step: int
    usd_per_trajectory: float
    usd_total: float

    def describe(self, price: Price, model: str) -> str:
        lines = [
            f"model {model}: ${price.prefill}/M prompt, ${price.sample}/M completion"
            + ("" if price.known else "  (NOT in prices.json: priced at the most expensive entry)"),
            f"assume {self.steps} steps/trajectory, ~{self.prompt_tokens_per_step} prompt + "
            f"{self.completion_tokens_per_step} completion tokens per step (no prefix-cache discount)",
            f"=> ~${self.usd_per_trajectory:.4f} per trajectory, ~${self.usd_total:.2f} for {self.n_trajectories}, "
            f"~${self.usd_per_trajectory * 100:.2f} per 100",
        ]
        return "\n".join(lines)


def estimate(n: int, price: Price, steps: int = 15, prompt_per_step: int = 8000, completion_per_step: int = 350) -> Estimate:
    """Prompt tokens per step is the average resent context (system + task + history), not just the new turn."""
    per = price.cost(steps * prompt_per_step, steps * completion_per_step)
    return Estimate(n, steps, prompt_per_step, completion_per_step, per, per * n)


class Budget:
    def __init__(self, max_usd: float, price: Price):
        self.max_usd, self.price, self.spent = max_usd, price, 0.0

    def charge(self, prompt_tokens: int, completion_tokens: int, cached_tokens: int = 0) -> float:
        c = self.price.cost(prompt_tokens, completion_tokens, cached_tokens)
        self.spent += c
        return c

    def check(self, next_call_prompt_tokens: int = 0) -> None:
        """Raise before a call that could cross the cap (assumes up to 2k completion tokens)."""
        worst_next = self.price.cost(next_call_prompt_tokens, 2048)
        if self.spent + worst_next > self.max_usd:
            raise BudgetExceeded(f"spend cap ${self.max_usd:.2f} reached (estimated ${self.spent:.4f} spent)")

    @property
    def remaining(self) -> float:
        return max(0.0, self.max_usd - self.spent)
