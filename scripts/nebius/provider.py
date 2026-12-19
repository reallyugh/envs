"""NebiusProvider: one preemptible GPU VM through the `nebius` CLI (scripts/compute/provider.py interface).

Command shapes are from docs.nebius.com (read 2026-12-09): `compute instance create` flags from the CLI reference, the
preemptible flags and their only supported values (`--preemptible-on-preemption stop`, `--recovery-policy fail`) from
compute/virtual-machines/preemptible, image family `ubuntu24.04-cuda13.0` (driver 580.x, CUDA 13.0) from
compute/storage/boot-disk-images, platform `gpu-h100-sxm` / preset `1gpu-16vcpu-200gb` (eu-north1) from
compute/virtual-machines/types. NOT run against the real CLI: `get-by-name`, the JSON shape of `create`/`get` output
(`metadata.id`, `status.state`) and `stop`/`delete` by `--id` are UNVERIFIED and marked where used.

Pricing. Spot prices on Nebius are uncapped (they can exceed on-demand; nebius.com/blog "Introducing spot pricing"), so
`--follows-spot-price` has no worst case and is refused by the cost guard. A run uses either a pricing policy with a max price
(`--spot-pricing-policy-id`; create it once with `nebius billing pricing-policy create ... --pricing-max-price-v1-max-price`),
whose max price is then the worst case, or on-demand at the list price.
"""
from __future__ import annotations

import datetime
import json
import re
import subprocess
from dataclasses import dataclass
from typing import Callable, Sequence

from scripts.compute.provider import ComputeProvider, JobHandle, JobStatus, Price, PriceUnavailable
from scripts.compute.spec import GpuSpec, JobSpec

PLATFORM_H100 = "gpu-h100-sxm"
PRESET_1GPU = "1gpu-16vcpu-200gb"
IMAGE_FAMILY = "ubuntu24.04-cuda13.0"     # driver 580.x / CUDA 13.0: matches a cu130 torch build
ON_DEMAND_H100 = 4.50                     # $/GPU-h, nebius.com/prices, read 2026-12-09
DISK_GIB_MONTH_WORST = 0.118              # $/GiB-month, "block volumes with 3x mirroring", the dearest block tier on the price page
HOURS_PER_MONTH = 730.0
PRICE_TABLE_DATE = "2026-12-09"
# (platform, preset) -> on-demand $/GPU-h. Only these are priced; any other combination is refused, so the cost guard never
# prices one GPU configuration while `create` asks for another.
ON_DEMAND_PRICES = {(PLATFORM_H100, PRESET_1GPU): ON_DEMAND_H100}
PRESET_RE = re.compile(r"^(\d+)gpu-")


class LaunchUnresolved(RuntimeError):
    """`create` succeeded but no instance id could be read or reconciled: a VM may exist and bill with no handle. The caller
    must look it up by `name` (unique per launch) and delete it; nothing here assumes it does not exist."""

    def __init__(self, msg: str, name: str):
        super().__init__(msg)
        self.name = name


@dataclass(frozen=True)
class Resolution:
    """What `get-by-name` says about a launch's VM: FOUND (with its id), MISSING (affirmatively not found) or UNRESOLVED (the
    lookup failed, timed out or gave no id: the VM may or may not exist)."""
    state: str
    id: str = ""
    detail: str = ""


def preset_gpus(preset: str) -> int | None:
    """GPUs in a preset name such as `1gpu-16vcpu-200gb` / `8gpu-128vcpu-1600gb`; None if the name has no GPU count."""
    m = PRESET_RE.match(preset or "")
    return int(m.group(1)) if m else None

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess]


def default_runner(argv: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(list(argv), capture_output=True, text=True, timeout=900, check=False)


@dataclass(frozen=True)
class NebiusTarget:
    project_id: str                 # --parent-id
    subnet_id: str
    region: str = "eu-north1"
    platform: str = PLATFORM_H100
    preset: str = PRESET_1GPU
    image_family: str = IMAGE_FAMILY
    disk_gib: int = 200
    disk_type: str = "network_ssd"
    pricing_policy_id: str = ""     # spot with a max price (bounded)
    max_gpu_price: float = 0.0      # that policy's max price per GPU-hour, as the user set it
    on_demand: bool = False         # on-demand at ON_DEMAND_H100 instead of spot

    def problems(self) -> list[str]:
        out = []
        if not self.project_id:
            out.append("--project-id is required (nebius iam project list, or the console)")
        if not self.subnet_id:
            out.append("--subnet-id is required (nebius vpc subnet list --parent-id <project>)")
        if self.on_demand and self.pricing_policy_id:
            out.append("--on-demand and --pricing-policy-id are mutually exclusive")
        if not self.on_demand and not self.pricing_policy_id:
            out.append("spot needs --pricing-policy-id (a max price; uncapped --follows-spot-price is refused), or use --on-demand")
        if self.pricing_policy_id and not self.max_gpu_price > 0:
            out.append("--max-gpu-price (the policy's max price per GPU-hour) is required with --pricing-policy-id")
        if preset_gpus(self.preset) is None:
            out.append(f"--preset {self.preset!r} does not start with '<N>gpu-': its GPU count (and so its price) is unknown")
        if self.on_demand and (self.platform, self.preset) not in ON_DEMAND_PRICES:
            out.append(f"no on-demand price for {self.platform} / {self.preset}; priced: {sorted(ON_DEMAND_PRICES)}")
        if not 100 <= self.disk_gib <= 2048:
            out.append("--disk-gib must be 100..2048 (a few small models, an inference venv and a task pool need about 100)")
        return out


def network_interfaces(subnet_id: str) -> str:
    return json.dumps([{"name": "eth0", "subnet_id": subnet_id, "ip_address": {}, "public_ip_address": {}}], separators=(",", ":"))


_NOT_FOUND = ("not found", "notfound", "not_found")
_NOT_INSTANCE = ("project", "parent", "subcommand", "unknown command", "unknown flag", "permission", "unauthenticated",
                 "unauthorized", "forbidden", "token")


def instance_not_found(text: str, ident: str) -> bool:
    """True only for a not-found that is about THIS instance (it names the instance or the name/id asked for) and not about
    the project, the CLI, or credentials. Anything else is not evidence that the VM is gone."""
    t = (text or "").lower()
    if not any(m in t for m in _NOT_FOUND) or any(m in t for m in _NOT_INSTANCE):
        return False
    return "instance" in t or (bool(ident) and ident.lower() in t)


USER_DATA_PLACEHOLDER = "<cloud-init user-data: {n} bytes, holds presigned URLs, not printed>"


class NebiusProvider(ComputeProvider):
    name = "nebius"

    def __init__(self, target: NebiusTarget, runner: Runner = default_runner, nebius_bin: str = "nebius"):
        self.t = target
        self.run = runner
        self.bin = nebius_bin

    # -- price: the one launchability check ---------------------------------------------------------------------------
    def validate_launchable(self, gpu: GpuSpec | None = None) -> Price:
        """The single gate before any spend: return the bounded price of this target, or raise PriceUnavailable.

        Checks that the preset names a GPU count, that the target is priced (an on-demand (platform, preset) pair in
        ON_DEMAND_PRICES, or a pricing policy with a max price), and, when `gpu` is given, that it asks for exactly that
        configuration (same platform, same GPU count as the preset). price() and launch() both go through it, and a launcher
        calls it before any durable side effect, so a configuration is never launched under another one's price."""
        t = self.t
        disk = DISK_GIB_MONTH_WORST / HOURS_PER_MONTH
        count = preset_gpus(t.preset)
        if count is None:
            raise PriceUnavailable(f"preset {t.preset!r} has no GPU count: refusing to price it")
        if gpu is not None and (gpu.type != t.platform or gpu.count != count):
            raise PriceUnavailable(f"job asks for {gpu.count} x {gpu.type}, the target (and its price) is {count} x "
                                   f"{t.platform} / {t.preset}: refusing to launch an unpriced configuration")
        if t.on_demand:
            gpu_hour = ON_DEMAND_PRICES.get((t.platform, t.preset))
            if gpu_hour is None:
                raise PriceUnavailable(f"no on-demand price for {t.platform} / {t.preset} (priced: {sorted(ON_DEMAND_PRICES)})")
            return Price(gpu_hour, disk, f"on-demand list price ({PRICE_TABLE_DATE})", True)
        if t.pricing_policy_id and t.max_gpu_price > 0:
            return Price(float(t.max_gpu_price), disk, f"pricing policy {t.pricing_policy_id} max price", True)
        raise PriceUnavailable("no bounded price: give --pricing-policy-id with --max-gpu-price, or --on-demand")

    def price(self) -> Price:
        return self.validate_launchable()

    # -- argv builders (pure; printed by --dry-run) ---------------------------------------------------------------------
    def create_argv(self, name: str, user_data: str) -> list[str]:
        t = self.t
        argv = [self.bin, "compute", "instance", "create", "--format", "json",
                "--parent-id", t.project_id, "--name", name,
                "--resources-platform", t.platform, "--resources-preset", t.preset,
                "--boot-disk-attach-mode", "read_write",
                "--boot-disk-managed-disk-name", f"{name}-boot",
                "--boot-disk-managed-disk-type", t.disk_type,
                "--boot-disk-managed-disk-size-gibibytes", str(int(t.disk_gib)),
                "--boot-disk-managed-disk-source-image-family-image-family", t.image_family,
                "--network-interfaces", network_interfaces(t.subnet_id),
                "--cloud-init-user-data", user_data]
        if not t.on_demand:
            argv += ["--preemptible-on-preemption", "stop", "--recovery-policy", "fail",
                     "--spot-pricing-policy-id", t.pricing_policy_id]
        return argv

    def get_argv(self, instance_id: str) -> list[str]:
        return [self.bin, "compute", "instance", "get", "--id", instance_id, "--format", "json"]

    def get_by_name_argv(self, name: str) -> list[str]:       # UNVERIFIED subcommand name
        return [self.bin, "compute", "instance", "get-by-name", "--parent-id", self.t.project_id, "--name", name, "--format", "json"]

    def stop_argv(self, instance_id: str) -> list[str]:
        return [self.bin, "compute", "instance", "stop", "--id", instance_id]

    def delete_argv(self, instance_id: str) -> list[str]:
        return [self.bin, "compute", "instance", "delete", "--id", instance_id]

    @staticmethod
    def printable(argv: Sequence[str]) -> list[str]:
        """argv for printing: the user-data value replaced by its size."""
        out = list(argv)
        for i, a in enumerate(out[:-1]):
            if a == "--cloud-init-user-data":
                out[i + 1] = USER_DATA_PLACEHOLDER.format(n=len(out[i + 1].encode()))
        return out

    # -- calls --------------------------------------------------------------------------------------------------------
    def _call(self, argv: Sequence[str]) -> subprocess.CompletedProcess:
        res = self.run(argv)
        if res.returncode != 0:
            # stderr of the CLI never contains the user-data; the argv is printed redacted
            raise RuntimeError(f"{' '.join(self.printable(argv)[:4])} failed (rc {res.returncode}): "
                               f"{(res.stderr or res.stdout or '').strip()[-400:]}")
        return res

    @staticmethod
    def _instance_id(stdout: str) -> str:
        try:
            doc = json.loads(stdout or "{}")
        except json.JSONDecodeError:
            return ""
        if not isinstance(doc, dict):
            return ""
        meta = doc.get("metadata")
        iid = (meta.get("id") if isinstance(meta, dict) else None) or doc.get("id") or ""      # UNVERIFIED output shape
        return iid if isinstance(iid, str) else ""

    def launch(self, job: JobSpec, *, deadline_epoch: int, user_data: str) -> JobHandle:
        self.validate_launchable(job.gpu)        # first: no runner call for an unpriced or mismatched configuration
        job.validate()
        res = self._call(self.create_argv(job.name, user_data))
        iid = self._instance_id(res.stdout)
        if not iid:
            # create exited 0 but its output names no instance: reconcile by the launch's unique instance name.
            r = self.resolve_instance(job.name)
            iid = r.id if r.state == "FOUND" else ""
            if not iid:
                raise LaunchUnresolved(f"create of {job.name} exited 0 but no instance id could be read or found by name: a VM "
                                       f"may be running and billing. Look it up (`{' '.join(self.get_by_name_argv(job.name))}`) "
                                       "and delete it", job.name)
        return JobHandle(self.name, iid, job.name, int(deadline_epoch))

    def resolve_instance(self, name: str) -> Resolution:
        """The one way to find a launch's VM: by its unique instance name, never by a stored id. Callers act on the id
        returned here, and do nothing (no slot reserved, no delete) when the answer is UNRESOLVED."""
        try:
            res = self.run(self.get_by_name_argv(name))
        except (subprocess.SubprocessError, OSError) as exc:     # a timeout or transport error: unknown, not "missing"
            return Resolution("UNRESOLVED", "", f"lookup failed ({type(exc).__name__})")
        if res.returncode != 0:
            text = res.stderr or res.stdout or ""
            if instance_not_found(text, name):
                return Resolution("MISSING")
            return Resolution("UNRESOLVED", "", f"lookup exited {res.returncode}: {text.strip()[-200:]}")
        iid = self._instance_id(res.stdout)
        return Resolution("FOUND", iid) if iid else Resolution("UNRESOLVED", "", "lookup output has no instance id")

    def _state(self, doc: dict) -> str:
        st = (doc.get("status") or {}).get("state") or doc.get("state") or "UNKNOWN"   # UNVERIFIED output shape
        return str(st).upper()

    @staticmethod
    def stop_epoch(st: JobStatus | None) -> float | None:
        """A stop time the provider itself reports for a STOPPED instance, as epoch seconds, else None. UNVERIFIED: the field
        names below are guesses at the `get` output; when none is present the cost guard falls back to the first time the
        launcher observed the VM stopped (always later, so never an undercount)."""
        if st is None or st.state != "STOPPED":
            return None
        status = (st.raw or {}).get("status") or {}
        for key in ("stopped_at", "stop_time"):
            v = status.get(key)
            if not v:
                continue
            try:
                if isinstance(v, (int, float)):
                    return float(v)
                return datetime.datetime.fromisoformat(str(v)).timestamp()
            except (TypeError, ValueError):
                return None
        return None

    def status(self, handle: JobHandle) -> JobStatus:
        argv = self.get_argv(handle.id) if handle.id else self.get_by_name_argv(handle.name)
        res = self.run(argv)
        if res.returncode != 0:
            text = (res.stderr or res.stdout or "").lower()
            if instance_not_found(text, handle.id or handle.name):
                return JobStatus("MISSING")
            raise RuntimeError(f"nebius compute instance get failed (rc {res.returncode}): {text.strip()[-300:]}")
        try:
            doc = json.loads(res.stdout or "{}")
        except json.JSONDecodeError:
            raise RuntimeError("nebius compute instance get: output is not JSON") from None
        return JobStatus(self._state(doc), doc)

    def stop(self, handle: JobHandle) -> JobStatus:
        self._call(self.stop_argv(handle.id))
        return self.status(handle)

    def delete(self, handle: JobHandle) -> JobStatus:
        self._call(self.delete_argv(handle.id))
        return self.status(handle)
