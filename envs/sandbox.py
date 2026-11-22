"""Sandboxes the agent's tools and the task scripts run in.

* ``DockerSandbox``: one container (SWE Harbor tasks, sysadmin tasks).
* ``DindSandbox``: a privileged ``docker:dind`` container with its own daemon, so
  Docker/OCI tasks can build, run and break containers without touching the host's.
* ``KubeSandbox``: a toolbox container (kubectl, jq, curl, kmon) pointed at a cluster
  through a kubeconfig, one fresh namespace per attempt. Works against kind, k3s,
  Colima's built-in k3s, or any kubeconfig context.

Every command runs inside the container under ``timeout -k`` so a hung command is
killed in the sandbox, not just abandoned by the caller.
"""

from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from envs.taskfmt import REPO_ROOT, Task

TOOLBOX_IMAGE = os.environ.get("TB_TOOLBOX_IMAGE", "tb-toolbox:latest")
DIND_IMAGE = os.environ.get("TB_DIND_IMAGE", "docker:27-dind")
DEFAULT_OPS_IMAGE = "python:3.12-slim"


@dataclass
class ExecResult:
    output: str
    exit_code: int
    duration_s: float
    timed_out: bool = False


def _run(args: list[str], *, input: bytes | None = None, timeout: float | None = None, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(args, input=input, capture_output=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:4])}... failed ({p.returncode}): {p.stderr.decode(errors='replace')[-2000:]}")
    return p


def docker(*args: str, input: bytes | None = None, timeout: float | None = 600, check: bool = True) -> subprocess.CompletedProcess:
    return _run(["docker", *args], input=input, timeout=timeout, check=check)


def image_exists(ref: str) -> bool:
    return docker("image", "inspect", ref, check=False).returncode == 0


def ensure_image(ref: str) -> None:
    if not image_exists(ref):
        docker("pull", "-q", ref, timeout=900)


class Sandbox:
    shell = "bash"
    workdir = "/"
    container: str
    env: dict[str, str]

    def exec(self, command: str, timeout: float = 120.0, cwd: str | None = None, stdin: bytes | None = None,
             env: dict[str, str] | None = None) -> ExecResult:
        merged = {**self.env, **(env or {})}
        args = ["docker", "exec", "-i", "-w", cwd or self.workdir]
        for k, v in merged.items():
            args += ["-e", f"{k}={v}"]
        t = max(1, int(timeout))
        args += [self.container, "timeout", "-k", "5", str(t), self.shell, "-c", "umask 022\n" + command]
        t0 = time.monotonic()
        try:
            p = subprocess.run(args, input=stdin or b"", capture_output=True, timeout=timeout + 15)
            out = p.stdout.decode(errors="replace") + p.stderr.decode(errors="replace")
            rc = p.returncode
            timed_out = rc == 124 or rc == 137
        except subprocess.TimeoutExpired:
            out, rc, timed_out = "", 124, True
        if timed_out:
            out += f"\n[command timed out after {t}s]"
        return ExecResult(out, rc, time.monotonic() - t0, timed_out)

    # Helpers for pi's read/write/edit tools.
    def read_file(self, path: str) -> tuple[str, int]:
        r = self.exec(f"cat -- {shlex.quote(path)}", timeout=30)
        return r.output, r.exit_code

    def write_file(self, path: str, content: str) -> ExecResult:
        q = shlex.quote(path)
        return self.exec(f"mkdir -p -- \"$(dirname -- {q})\" && cat > {q}", timeout=30, stdin=content.encode())

    def put(self, local: Path, remote: str) -> None:
        self.exec(f"mkdir -p -- {shlex.quote(str(Path(remote).parent))}", timeout=30)
        docker("cp", str(local), f"{self.container}:{remote}")

    def put_dir(self, local: Path, remote: str) -> None:
        """Copy the contents of a local directory into remote (created if missing)."""
        self.exec(f"mkdir -p -- {shlex.quote(remote)}", timeout=30, cwd="/")
        docker("cp", f"{local}/.", f"{self.container}:{remote}")

    def run_script(self, local_script: Path, timeout: float, env: dict[str, str] | None = None) -> ExecResult:
        """Copy a script in under a random name, run it, delete it. The agent never sees it before or after."""
        remote = f"/var/.tb-{uuid.uuid4().hex}.sh"  # not /tmp: dind mounts a tmpfs there that hides docker cp
        self.put(local_script, remote)
        try:
            return self.exec(f"{self.shell} {remote}", timeout=timeout, cwd="/", env=env)
        finally:
            self.exec(f"rm -f {remote}", timeout=15)

    def close(self) -> None:
        docker("rm", "-f", self.container, check=False, timeout=60)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class DockerSandbox(Sandbox):
    def __init__(self, image: str, workdir: str = "/", name: str | None = None, env: dict[str, str] | None = None,
                 cpus: float = 2, memory_mb: int = 4096, network: str = "bridge"):
        self.image, self.workdir, self.env = image, workdir, dict(env or {})
        self.container = name or f"tb-{uuid.uuid4().hex[:12]}"
        docker("run", "-d", "--name", self.container, "--network", network, f"--cpus={cpus}", f"--memory={memory_mb}m",
               "--label", "tb.sandbox=1", "--entrypoint", "sleep", image, "infinity")
        self.exec(f"mkdir -p {workdir}", timeout=10, cwd="/")
        if self.exec("command -v bash >/dev/null", timeout=10, cwd="/").exit_code != 0:
            self.shell = "sh"


class DindSandbox(Sandbox):
    """Privileged docker:dind. Images listed in the task are copied in from the host so no registry is needed."""

    shell = "sh"

    def __init__(self, images: list[str], workdir: str = "/work", env: dict[str, str] | None = None, start_timeout: float = 90):
        self.workdir, self.env = workdir, dict(env or {})
        self.container = f"tb-dind-{uuid.uuid4().hex[:12]}"
        ensure_image(DIND_IMAGE)
        docker("run", "-d", "--privileged", "--name", self.container, "--label", "tb.sandbox=1",
               "-e", "DOCKER_TLS_CERTDIR=", DIND_IMAGE)
        deadline = time.monotonic() + start_timeout
        while self.exec("docker info >/dev/null 2>&1", timeout=10, cwd="/").exit_code != 0:
            if time.monotonic() > deadline:
                logs = docker("logs", "--tail", "20", self.container, check=False).stderr.decode(errors="replace")
                self.close()
                raise RuntimeError(f"dind daemon did not start: {logs}")
            time.sleep(2)
        self.exec(f"mkdir -p {workdir}", timeout=10, cwd="/")
        for ref in images:
            ensure_image(ref)
            saved = docker("save", ref, timeout=600).stdout
            r = self.exec("docker load -q", timeout=600, stdin=saved)
            if r.exit_code != 0:
                raise RuntimeError(f"loading {ref} into dind failed: {r.output}")


class KubeSandbox(Sandbox):
    """Toolbox container + kubeconfig + a per-attempt namespace.

    cluster: "kubeconfig" (use KUBECONFIG/context as is: Colima k3s, k3s, EKS/GKE),
             "kind" (uses `kind get kubeconfig --internal` on the kind network, preloads images).
    """

    def __init__(self, task: Task, cluster: str = "kubeconfig", kind_name: str = "tb", kubeconfig: str | None = None,
                 context: str | None = None, network: str | None = None, env: dict[str, str] | None = None):
        self.workdir = "/work"
        self.namespace = f"tb-{task.slug[:40]}-{uuid.uuid4().hex[:5]}".lower()
        self.env = {"NS": self.namespace, **(env or {})}
        self.cluster = cluster if cluster != "kubeconfig" else (context or "current-context")
        self.container = f"tb-kube-{uuid.uuid4().hex[:12]}"
        self._tmp = tempfile.TemporaryDirectory(prefix="tb-kube-")
        kc_path = Path(self._tmp.name) / "config"
        if cluster == "kind":
            kc_path.write_bytes(_run(["kind", "get", "kubeconfig", "--internal", "--name", kind_name]).stdout)
            net = network or "kind"
            for ref in task.images:
                ensure_image(ref)
                _run(["kind", "load", "docker-image", "--name", kind_name, ref], timeout=900)
        else:
            src = Path(kubeconfig or os.environ.get("KUBECONFIG", "~/.kube/config").split(os.pathsep)[0]).expanduser()
            if not src.exists():
                raise RuntimeError(f"no kubeconfig at {src}")
            args = ["kubectl", "--kubeconfig", str(src), "config", "view", "--raw", "--minify", "--flatten"]
            if context:
                args += ["--context", context]
            kc_path.write_bytes(_run(args, timeout=30).stdout)
            net = network or "host"  # Colima / k3s API on 127.0.0.1 inside the VM or host
        kc_path.chmod(0o644)
        ensure_toolbox()
        docker("run", "-d", "--name", self.container, "--network", net, "--label", "tb.sandbox=1",
               "-v", f"{kc_path}:/root/.kube/config:ro", "--entrypoint", "sleep", TOOLBOX_IMAGE, "infinity")
        self.exec(f"mkdir -p /work && kubectl create namespace {self.namespace} >/dev/null", timeout=60, cwd="/")

    def close(self) -> None:
        self.exec(f"kubectl delete namespace {self.namespace} --wait=false >/dev/null 2>&1", timeout=60)
        super().close()
        self._tmp.cleanup()


def _is_disposable_vm() -> bool:
    return bool(os.environ.get("COLAB_RELEASE_TAG") or os.environ.get("TB_ALLOW_LOCAL") == "1")


class LocalSandbox(Sandbox):
    """Docker-free sandbox for SWE (Harbor) tasks on a throwaway VM such as Google Colab.

    It reproduces the Docker layout on the VM itself (/app, /tests, /logs/verifier) so traces
    and tests see the same paths as in Docker. That means it deletes and rewrites /app, so it
    refuses to run unless the machine is disposable: Colab (COLAB_RELEASE_TAG set) or TB_ALLOW_LOCAL=1.
    There is no isolation from the VM beyond that; the safeagents guard still screens tool calls.
    """

    shell = "bash"
    container = "local"

    def __init__(self, task: Task, workdir: str = "/app"):
        if not _is_disposable_vm():
            raise RuntimeError("LocalSandbox rewrites /app and runs agent commands on this machine; "
                               "use it only on Colab or set TB_ALLOW_LOCAL=1 on a throwaway VM")
        if task.layout != "harbor":
            raise RuntimeError(f"{task.id}: only SWE tasks can run without Docker")
        self.workdir, self.env = workdir, {}
        for d in ("/app", "/tests", "/logs/verifier"):
            shutil.rmtree(d, ignore_errors=True)
        shutil.copytree(task.path / "environment" / "app", "/app")
        git = "git -c user.email=env@harbor.local -c user.name='Harbor Env'"
        self.exec(f"git init -q && {git} add -A && {git} commit -q -m 'Initial buggy repo'", timeout=60)

    def exec(self, command: str, timeout: float = 120.0, cwd: str | None = None, stdin: bytes | None = None,
             env: dict[str, str] | None = None) -> ExecResult:
        merged = {**os.environ, **self.env, **(env or {})}
        for k in [k for k in merged if k.endswith(("_API_KEY", "_TOKEN")) or k in ("TINKER_API_KEY",)]:
            merged.pop(k)  # keep provider keys out of the agent's shell
        t0 = time.monotonic()
        p = subprocess.Popen([self.shell, "-c", "umask 022\n" + command], cwd=cwd or self.workdir, env=merged,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            out, _ = p.communicate(stdin or b"", timeout=timeout)
            rc, timed_out = p.returncode, False
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)  # kill the whole process group, not just bash
            out, _ = p.communicate()
            rc, timed_out = 124, True
        text = out.decode(errors="replace") + (f"\n[command timed out after {int(timeout)}s]" if timed_out else "")
        return ExecResult(text, rc, time.monotonic() - t0, timed_out)

    def put(self, local: Path, remote: str) -> None:
        Path(remote).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(local, remote)

    def put_dir(self, local: Path, remote: str) -> None:
        shutil.copytree(local, remote, dirs_exist_ok=True)

    def close(self) -> None:
        for d in ("/tests", "/logs/verifier"):
            shutil.rmtree(d, ignore_errors=True)


def ensure_toolbox() -> None:
    if not image_exists(TOOLBOX_IMAGE):
        docker("build", "-q", "-t", TOOLBOX_IMAGE, "-f", str(REPO_ROOT / "envs" / "toolbox" / "Dockerfile"), str(REPO_ROOT / "envs"), timeout=1800)


def harbor_image(task: Task) -> str:
    tag = f"tb-swe-{task.slug}".lower().replace("_", "-")
    if not image_exists(tag):
        docker("build", "-q", "-t", tag, str(task.path / "environment"), timeout=1800)
    return tag


def ops_image(task: Task) -> str:
    df = task.path / "sandbox.Dockerfile"
    if df.exists():
        tag = f"tb-{task.family}-{task.slug}".lower()
        if not image_exists(tag):
            docker("build", "-q", "-t", tag, "-f", str(df), str(task.path), timeout=1800)
        return tag
    ref = task.image or DEFAULT_OPS_IMAGE
    if ref == "tb-sysadmin":
        # Local image with procps/iproute2/lsof. Task oracles never depend on those tools, so if the
        # build can't reach Debian mirrors we fall back to the bare python image (set TB_SYSADMIN_IMAGE to force one).
        ref = os.environ.get("TB_SYSADMIN_IMAGE", "tb-sysadmin")
        if ref == "tb-sysadmin" and not image_exists(ref):
            try:
                docker("build", "-q", "-t", ref, "-f", str(REPO_ROOT / "envs" / "images" / "sysadmin.Dockerfile"),
                       str(REPO_ROOT / "envs" / "images"), timeout=1800)
            except RuntimeError as e:
                print(f"[envs] tb-sysadmin build failed, using {DEFAULT_OPS_IMAGE}: {str(e)[-200:]}", file=sys.stderr)
                ref = DEFAULT_OPS_IMAGE
        if ref != "tb-sysadmin":
            ensure_image(ref)
        return ref
    ensure_image(ref)
    return ref


def open_sandbox(task: Task, backend: str | None = None, **kube_kwargs) -> Sandbox:
    backend = backend or task.backend
    if backend == "local":
        return LocalSandbox(task)
    if task.layout == "harbor":
        return DockerSandbox(harbor_image(task), workdir="/app")
    if task.family == "docker" or backend == "dind":
        return DindSandbox(task.images)
    if task.family == "k8s":
        return KubeSandbox(task, cluster="kind" if backend == "kind" else "kubeconfig", **kube_kwargs)
    return DockerSandbox(ops_image(task), workdir="/root")
