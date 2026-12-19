"""JobSpec and Storage: the provider-neutral vocabulary of docs/COMPUTE_ABSTRACTION.md. Stdlib only, no network.

A JobSpec is what to run; a provider turns it into a pod, a Modal function call or a VM. Secrets appear only as NAMES
(`secrets`); `env` holds non-secret settings, and `validate()` refuses an env that looks like it carries a credential.
"""
from __future__ import annotations

import hashlib
import re
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SECRET_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
ENV_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")
SECRETISH_ENV_RE = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL", re.I)
MAX_CAP_MINUTES = 1440
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


class SpecError(ValueError):
    """The JobSpec is invalid."""


class StorageError(RuntimeError):
    """A storage operation failed or its read-back did not match."""


@dataclass(frozen=True)
class GpuSpec:
    type: str                 # provider's own id: "H200", "NVIDIA H200", "gpu-h200-sxm"
    count: int = 1
    region: str = ""          # "" = provider default


@dataclass(frozen=True)
class CodeRef:
    """What code to run. `sha` is the pinned commit (40 hex); "" with kind "local" = the launcher's working tree."""
    repo: str = "reallyugh/envs"
    sha: str = ""
    kind: str = "tarball"     # tarball: provider fetches the commit | local: the launcher ships its directory


@dataclass(frozen=True)
class StorageMount:
    name: str                 # RunPod volume id, Modal Volume name, bucket or disk name
    path: str = "/workspace"
    expected_free_gb: float = 0.0   # the job's own estimate; a provider that can report free space refuses below it


@dataclass(frozen=True)
class JobSpec:
    name: str                                   # run name; also the run directory under <mount>/runs
    toolchain: str                              # image reference or toolchain id (a container image, an image + setup)
    gpu: GpuSpec
    cap_minutes: int                            # hard deadline: the job is stopped this many minutes after start
    max_dollars: float                          # worst-case spend; launch is refused above it
    entry: tuple[str, ...]                      # entry command (argv, no shell)
    env: Mapping[str, str] = field(default_factory=dict)       # non-secret settings only
    secrets: tuple[str, ...] = ()               # secret NAMES the job needs (provider maps each to its own store)
    code: CodeRef = field(default_factory=CodeRef)
    storage: StorageMount | None = None
    cpu: float = 0.0                            # CPU cores billed on top of the GPU (Modal); 0 = provider default
    memory_gb: int = 0                          # memory billed on top of the GPU (Modal); 0 = provider default

    def validate(self) -> "JobSpec":
        if not NAME_RE.match(self.name):
            raise SpecError("name must match [A-Za-z0-9][A-Za-z0-9._-]*")
        if not self.toolchain:
            raise SpecError("toolchain (image) is required")
        if isinstance(self.gpu.count, bool) or not isinstance(self.gpu.count, int) or not 1 <= self.gpu.count <= 8:
            raise SpecError("gpu.count must be an integer 1-8")
        if isinstance(self.cap_minutes, bool) or not isinstance(self.cap_minutes, int) or not 1 <= self.cap_minutes <= MAX_CAP_MINUTES:
            raise SpecError(f"cap_minutes must be an integer between 1 and {MAX_CAP_MINUTES}")
        if not isinstance(self.max_dollars, (int, float)) or isinstance(self.max_dollars, bool) or not self.max_dollars > 0:
            raise SpecError("max_dollars must be a positive number")
        if not self.entry or not all(isinstance(a, str) and a for a in self.entry):
            raise SpecError("entry must be a non-empty argv of strings")
        for key, value in self.env.items():
            if not ENV_NAME_RE.match(key):
                raise SpecError(f"bad env name {key!r}")
            if SECRETISH_ENV_RE.search(key):
                raise SpecError(f"env {key} looks like a credential: list its NAME in `secrets`, never a value")
            if "{{" in str(value):
                raise SpecError(f"env {key}: provider placeholders belong in `secrets`, not `env`")
        for s in self.secrets:
            if not SECRET_NAME_RE.match(s):
                raise SpecError(f"bad secret name {s!r}")
        if self.code.kind == "tarball" and not SHA_RE.match(self.code.sha):
            raise SpecError("code.sha must be a full 40-hex commit for a tarball delivery (pin the code)")
        if self.code.kind not in ("tarball", "local"):
            raise SpecError("code.kind must be 'tarball' or 'local'")
        if self.cpu < 0 or self.memory_gb < 0:
            raise SpecError("cpu and memory_gb must not be negative")
        return self


@dataclass(frozen=True)
class StorageEntry:
    path: str
    size: int
    is_dir: bool = False


@dataclass(frozen=True)
class StorageUsage:
    """None means the provider cannot say. A caller that needs headroom must treat None as 'unproven', not as 'plenty'."""
    used_bytes: int | None
    quota_bytes: int | None

    @property
    def free_bytes(self) -> int | None:
        if self.used_bytes is None or self.quota_bytes is None:
            return None
        return max(self.quota_bytes - self.used_bytes, 0)


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


class Storage(ABC):
    """Persistent output of a job. `put` and `get` verify what they wrote (size and sha256) and raise StorageError if the
    read-back differs: a full RunPod network volume returned success for 0-byte writes."""

    @abstractmethod
    def put(self, local: str | Path, remote: str) -> None: ...

    @abstractmethod
    def get(self, remote: str, local: str | Path) -> None: ...

    @abstractmethod
    def commit(self) -> None:
        """Make everything written so far durable (Modal Volume.commit, fsync of a mounted disk, an upload barrier)."""

    @abstractmethod
    def ls(self, prefix: str = "") -> list[StorageEntry]: ...

    @abstractmethod
    def usage(self) -> StorageUsage: ...

    def require_free(self, needed_bytes: int) -> None:
        """Fail closed: refuse unless free space is known and sufficient."""
        free = self.usage().free_bytes
        if free is None:
            raise StorageError("storage cannot report quota and usage; refusing to rely on it")
        if free < needed_bytes:
            raise StorageError(f"storage has {free} bytes free, need {needed_bytes}")


def _safe_remote(remote: str) -> str:
    parts = [p for p in str(remote).split("/") if p not in ("", ".")]
    if ".." in parts:
        raise StorageError("remote path must not contain '..'")
    return "/".join(parts)


class MountedDirStorage(Storage):
    """A directory on a mounted filesystem: a RunPod network volume at /workspace, a VM data disk, a test tmp dir.

    `quota_bytes` is the DECLARED size (from the provider API, e.g. GET /network-volumes/<id>), because the filesystem
    itself may report the host's size and not the volume's quota. Without it quota is unknown and require_free refuses."""

    def __init__(self, root: str | Path, quota_bytes: int | None = None, sync=None):
        self.root = Path(root)
        self.quota_bytes = quota_bytes
        self._sync = sync or self._os_sync

    @staticmethod
    def _os_sync() -> None:
        import os
        os.sync()

    def _path(self, remote: str) -> Path:
        return self.root / _safe_remote(remote)

    def put(self, local, remote):
        src, dst = Path(local), self._path(remote)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        if dst.stat().st_size != src.stat().st_size or sha256_file(dst) != sha256_file(src):
            raise StorageError(f"read-back of {remote} does not match what was written (size or sha256)")

    def get(self, remote, local):
        src, dst = self._path(remote), Path(local)
        if not src.is_file():
            raise StorageError(f"no such file: {remote}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        if sha256_file(dst) != sha256_file(src):
            raise StorageError(f"copy of {remote} does not match")

    def commit(self):
        self._sync()

    def ls(self, prefix=""):
        base = self._path(prefix)
        if not base.exists():
            return []
        if base.is_file():
            return [StorageEntry(_safe_remote(prefix), base.stat().st_size)]
        return sorted((StorageEntry(str(p.relative_to(self.root)), 0 if p.is_dir() else p.stat().st_size, p.is_dir())
                       for p in base.iterdir()), key=lambda e: e.path)

    def usage(self):
        used = sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file()) if self.root.exists() else 0
        return StorageUsage(used_bytes=used, quota_bytes=self.quota_bytes)


class ModalVolumeStorage(Storage):
    """Wraps a modal.Volume (duck-typed: listdir, batch_upload, read_file, commit).
    UNVERIFIED against a live Volume (nothing here talks to Modal in the tests; they use a fake with this shape).
    Modal documents no quota or usage call for a Volume, so usage() reports None for both: callers must not assume headroom."""

    def __init__(self, volume):
        self.volume = volume

    def put(self, local, remote):
        local = Path(local)
        with self.volume.batch_upload(force=True) as batch:
            batch.put_file(str(local), "/" + _safe_remote(remote))
        self.volume.commit()
        got = b"".join(self.volume.read_file("/" + _safe_remote(remote)))
        if len(got) != local.stat().st_size or hashlib.sha256(got).hexdigest() != sha256_file(local):
            raise StorageError(f"read-back of {remote} does not match what was written (size or sha256)")

    def get(self, remote, local):
        local = Path(local)
        local.parent.mkdir(parents=True, exist_ok=True)
        with open(local, "wb") as f:
            for chunk in self.volume.read_file("/" + _safe_remote(remote)):
                f.write(chunk)

    def commit(self):
        self.volume.commit()

    def ls(self, prefix=""):
        out = []
        for e in self.volume.listdir("/" + _safe_remote(prefix)):
            is_dir = getattr(e, "type", None) in ("DIRECTORY", 2) or str(getattr(e, "type", "")).endswith("DIRECTORY")
            out.append(StorageEntry(str(e.path).lstrip("/"), int(getattr(e, "size", 0) or 0), is_dir))
        return out

    def usage(self):
        return StorageUsage(used_bytes=None, quota_bytes=None)
