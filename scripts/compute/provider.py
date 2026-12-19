"""The small provider interface of docs/COMPUTE_ABSTRACTION.md, plus the one shared cost guard.

`scripts/nebius/provider.py` implements it.

Stdlib only, no network. A provider gets its CLI or API runner injected, so tests use fakes.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from .spec import JobSpec


class BudgetError(RuntimeError):
    """The launch would exceed the dollar cap or eat into the credit headroom."""


class PriceUnavailable(RuntimeError):
    """No bounded price: refuse rather than guess (docs/COMPUTE_ABSTRACTION.md, cost rules)."""


@dataclass(frozen=True)
class Price:
    gpu_hour: float            # dollars per GPU-hour, the WORST case the provider can charge for this launch
    disk_gib_hour: float       # dollars per GiB-hour of the boot disk (billed while running AND while stopped)
    source: str                # where the number comes from (a pricing policy's max price, an on-demand list price)
    bounded: bool              # False if the provider can charge more than gpu_hour (an uncapped spot price)


@dataclass(frozen=True)
class CostPlan:
    hours: float               # hard cap of this launch, boot to deadline
    gpu_count: int
    price: Price
    disk_gib: int
    stopped_hours: float       # allowance for a stopped VM's disk before someone deletes it
    prior_dollars: float       # upper bound already spent by earlier launches of the same run
    max_dollars: float
    credit: float
    headroom: float

    @property
    def gpu_dollars(self) -> float:
        return self.hours * self.gpu_count * self.price.gpu_hour

    @property
    def disk_dollars(self) -> float:
        return (self.hours + self.stopped_hours) * self.disk_gib * self.price.disk_gib_hour

    @property
    def launch_dollars(self) -> float:
        return round(self.gpu_dollars + self.disk_dollars, 4)

    @property
    def total_dollars(self) -> float:
        return round(self.prior_dollars + self.launch_dollars, 4)

    def as_dict(self) -> dict:
        return {"hours": self.hours, "gpu_count": self.gpu_count, "gpu_hour": self.price.gpu_hour, "price_source": self.price.source,
                "disk_gib": self.disk_gib, "stopped_hours": self.stopped_hours, "gpu_dollars": round(self.gpu_dollars, 4),
                "disk_dollars": round(self.disk_dollars, 4), "launch_dollars": self.launch_dollars,
                "prior_dollars": round(self.prior_dollars, 4), "total_dollars": self.total_dollars,
                "max_dollars": self.max_dollars, "credit": self.credit, "headroom": self.headroom}


def check_budget(plan: CostPlan) -> CostPlan:
    """Refuse unless the price is bounded, the run total (earlier launches plus this one, worst case) is within max_dollars, and
    max_dollars itself leaves `headroom` of the credit unspent. Returns the plan unchanged when it passes."""
    if not plan.price.bounded:
        raise PriceUnavailable(f"price from {plan.price.source} is not bounded: a worst case cannot be computed")
    if plan.price.gpu_hour <= 0 or plan.hours <= 0:
        raise BudgetError("price and hours must be positive")
    if plan.max_dollars > plan.credit - plan.headroom + 1e-9:
        raise BudgetError(f"--max-dollars {plan.max_dollars:.2f} leaves less than ${plan.headroom:.2f} of the ${plan.credit:.2f} credit")
    if plan.total_dollars > plan.max_dollars + 1e-9:
        raise BudgetError(f"worst case ${plan.total_dollars:.2f} (earlier launches ${plan.prior_dollars:.2f} + this one "
                          f"${plan.launch_dollars:.2f}: {plan.hours:g} h x ${plan.price.gpu_hour:.2f}/GPU-h + disk) is above "
                          f"--max-dollars {plan.max_dollars:.2f}"
                          + ("; on-demand is too dear for this cap: use the spot/preemptible path with a pricing policy "
                             "(--pricing-policy-id and --max-gpu-price) instead of --on-demand" if "on-demand" in plan.price.source else ""))
    return plan


@dataclass(frozen=True)
class JobHandle:
    provider: str
    id: str
    name: str
    deadline_epoch: int


@dataclass(frozen=True)
class JobStatus:
    state: str                 # provider's own state name, upper case (RUNNING, STOPPED, DELETED, ...); "MISSING" if not found
    raw: dict = field(default_factory=dict)


class ComputeProvider(ABC):
    """Create, read back, stop and delete one GPU job. The launch sequence (validate, price, guard, launch, read back) lives in
    the caller; a provider only talks to its own API."""
    name: str = ""

    @abstractmethod
    def price(self) -> Price: ...

    @abstractmethod
    def launch(self, job: JobSpec, *, deadline_epoch: int, user_data: str) -> JobHandle: ...

    @abstractmethod
    def status(self, handle: JobHandle) -> JobStatus: ...

    @abstractmethod
    def stop(self, handle: JobHandle) -> JobStatus: ...

    @abstractmethod
    def delete(self, handle: JobHandle) -> JobStatus: ...
