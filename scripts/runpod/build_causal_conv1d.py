#!/usr/bin/env python3
"""Build and install causal-conv1d for ONLY the GPU architectures you name (stdlib only).

Why: causal-conv1d 1.7.0's setup.py hardcodes one `-gencode` per architecture (sm_75, 80, 87, 90, 100, 120, and with
nvcc >= 13 also 103, 110, 121) and ignores TORCH_CUDA_ARCH_LIST. Nine architectures is nine nvcc passes over the same four
kernels: on a Colab L4 `pip install causal-conv1d` ran for more than 17 minutes without finishing. The extension only needs
the architecture of the GPU it will run on (sm_89 for an L4, sm_90 for H100/H200, sm_100 for B200).

This script downloads the pinned sdist (sha256 verified), rewrites the architecture block of setup.py to the requested
list (AST-checked; it refuses to build if the block is not what it expects), builds with ninja, installs, and then runs
an import check (torch first, then the compiled extension). Nothing else about the build changes.

  python build_causal_conv1d.py --archs 8.9                  # or CAUSAL_CONV1D_ARCHS=8.9 (sm_89, 89, 8.9 all work)
  python build_causal_conv1d.py                              # CAUSAL_CONV1D_ARCHS, else TORCH_CUDA_ARCH_LIST, else nvidia-smi
  python build_causal_conv1d.py --try-official-wheel         # first look for the upstream prebuilt wheel for this torch/CUDA/python
  python build_causal_conv1d.py --sdist FILE --no-install    # tests / offline: patch and build a wheel only

Toolchain: if nvcc is missing or its CUDA major differs from torch's, nvcc and the headers are installed from PyPI (CUDA 13).
Env: CAUSAL_CONV1D_ARCHS, MAX_JOBS (default: min(CPUs, RAM/4 GiB, 8)), CC/CXX/CUDAHOSTCXX (left alone: set them if the
interpreter's own sysconfig names a compiler that is not installed). Exit codes: 0 installed and imports, 1 build or import
failed, 2 bad usage (no architecture could be determined, unparseable list).
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

VERSION = "1.7.0"
SDIST_URL = ("https://files.pythonhosted.org/packages/f4/d1/eba27735f31bd5527d39a3c7f693e6ded7b844cab275db719a15ad37b6cd/"
             "causal_conv1d-1.7.0.tar.gz")
SDIST_SHA256 = "3202758494eaa7b597ce1c282dfa188889506bfcb92cad3c407d26736bfcd32b"
SDIST_MAX_BYTES = 16 * 1024 * 1024
ARCH_ENV = "CAUSAL_CONV1D_ARCHS"
RELEASE_URL = "https://github.com/Dao-AILab/causal-conv1d/releases/download/{tag}/{name}"
# Import check: torch first (the .so has no RPATH to torch/lib), then the compiled extension.
IMPORT_CHECK = ("import torch; import causal_conv1d_cuda, causal_conv1d; "
                "from causal_conv1d import causal_conv1d_fn, causal_conv1d_update; "
                "print('causal_conv1d', getattr(causal_conv1d, '__version__', '?'), 'extension', causal_conv1d_cuda.__file__)")


class BuildError(RuntimeError):
    pass


# ------------------------------------------------------------------ architectures
def normalize_arch(token: str) -> str:
    """'sm_89' | 'compute_89' | '89' | '8.9' | '10.0' | '100' -> '8.9' / '10.0'. Suffixes (a, +PTX) are refused."""
    t = token.strip().lower()
    t = re.sub(r"^(sm_|compute_|sm|compute)", "", t)
    m = re.fullmatch(r"(\d+)\.(\d)", t)
    if m:
        return f"{int(m.group(1))}.{m.group(2)}"
    m = re.fullmatch(r"(\d{2,3})", t)           # 75, 89, 90, 100, 120: the last digit is the minor version
    if m:
        return f"{int(t[:-1])}.{t[-1]}"
    raise BuildError(f"cannot parse GPU architecture {token!r} (use e.g. 8.9, 89, sm_89)")


def parse_archs(text: str) -> list[str]:
    """'8.9;9.0', '8.9,9.0', 'sm_89 sm_90' -> ['8.9', '9.0'] (order kept, duplicates dropped)."""
    out: list[str] = []
    for tok in re.split(r"[;,\s]+", text or ""):
        if tok:
            a = normalize_arch(tok)
            if a not in out:
                out.append(a)
    return out


def sm(arch: str) -> str:
    return arch.replace(".", "")


def gencode_flags(archs: list[str]) -> list[str]:
    flags: list[str] = []
    for a in archs:
        flags += ["-gencode", f"arch=compute_{sm(a)},code=sm_{sm(a)}"]
    return flags


def detect_archs(environ=None, run=subprocess.run) -> tuple[list[str], str]:
    """(archs, where they came from). Explicit settings win; the visible GPU is the last resort."""
    environ = os.environ if environ is None else environ
    for var in (ARCH_ENV, "TORCH_CUDA_ARCH_LIST"):
        archs = parse_archs((environ.get(var) or "").replace("+PTX", ""))
        if archs:
            return archs, var
    try:
        res = run(["nvidia-smi", "--query-gpu=compute_cap", "--format=csv,noheader"], capture_output=True, text=True, timeout=30)
        archs = parse_archs(res.stdout) if res.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        archs = []
    if archs:
        return archs, "nvidia-smi"
    raise BuildError(f"no architecture: set {ARCH_ENV} (e.g. 8.9 for an L4, 9.0 for H100/H200), pass --archs, or run on a GPU")


# ------------------------------------------------------------------ setup.py patch
def patch_setup(source: str, archs: list[str]) -> str:
    """Replace setup.py's `-gencode` list with exactly `archs`, keeping every other flag.

    Upstream builds `cc_flag = []`, appends -DBUILD_PYTHON_PACKAGE on ROCm, and on CUDA appends one `-gencode` /
    `arch=compute_NN,code=sm_NN` string per architecture (the later ones under `if bare_metal_version >= ...`). Every such
    append statement becomes `pass`; the initialiser becomes the requested list on CUDA and stays empty on ROCm. Anything
    that does not look like that raises, so a changed upstream never builds with an unknown architecture set."""
    if not archs:
        raise BuildError("no architectures given")
    tree, lines, inits, removed = ast.parse(source), source.splitlines(), [], 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "cc_flag" for t in node.targets):
            if not isinstance(node.value, ast.List) or node.value.elts or node.end_lineno != node.lineno:
                raise BuildError("unexpected cc_flag initializer; refusing an unproven CUDA build")
            inits.append(node)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            call = node.value
            if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name) and call.func.value.id == "cc_flag":
                if call.func.attr != "append" or len(call.args) != 1 or not isinstance(call.args[0], ast.Constant) \
                        or not isinstance(call.args[0].value, str):
                    raise BuildError("unexpected cc_flag mutation; refusing an unproven CUDA build")
                flag = call.args[0].value
                if flag == "-gencode" or flag.startswith("arch="):
                    if node.end_lineno != node.lineno:
                        raise BuildError("unexpected multiline architecture mutation")
                    indent = lines[node.lineno - 1][:node.col_offset]
                    lines[node.lineno - 1] = indent + "pass  # architecture list replaced (build_causal_conv1d.py)"
                    removed += 1
    if len(inits) != 1 or removed < 2:
        raise BuildError("expected architecture block not found in setup.py; refusing the build")
    if "HIP_BUILD" not in source:
        raise BuildError("setup.py has no HIP_BUILD guard; refusing the build")
    init = inits[0]
    lines[init.lineno - 1] = lines[init.lineno - 1][:init.col_offset] + f"cc_flag = [] if HIP_BUILD else {gencode_flags(archs)!r}"
    patched = "\n".join(lines) + "\n"
    consts = [n.value for n in ast.walk(ast.parse(patched)) if isinstance(n, ast.Constant) and isinstance(n.value, str)
              and (n.value == "-gencode" or n.value.startswith("arch=compute_"))]
    want = [f"arch=compute_{sm(a)},code=sm_{sm(a)}" for a in archs]
    if consts.count("-gencode") != len(archs) or sorted(c for c in consts if c != "-gencode") != sorted(want):
        raise BuildError("could not prove the patched setup.py names exactly the requested architectures")
    compile(patched, "setup.py", "exec")
    return patched


def requested_archs_in(setup_source: str) -> list[str]:
    """The sm_NN targets named in a setup.py (for the log and the tests)."""
    return re.findall(r"arch=compute_\d+,code=sm_(\d+)", setup_source)


# ------------------------------------------------------------------ sdist
def read_verified_sdist(path: str | None = None, url: str | None = None, sha256: str | None = None) -> bytes:
    url, sha256 = url or SDIST_URL, sha256 or SDIST_SHA256
    if path:
        data = Path(path).read_bytes()
    else:
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read(SDIST_MAX_BYTES + 1)
    if len(data) > SDIST_MAX_BYTES or hashlib.sha256(data).hexdigest() != sha256:
        raise BuildError("pinned causal-conv1d sdist failed its SHA256/size check")
    return data


def extract_sdist(data: bytes, dest: str | Path) -> Path:
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for member in archive.getmembers():
            p = Path(member.name)
            if p.is_absolute() or ".." in p.parts or member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                raise BuildError(f"unsafe archive member {member.name!r}")
        archive.extractall(dest, filter="data")
    src = Path(dest) / f"causal_conv1d-{VERSION}"
    if not (src / "setup.py").is_file():
        raise BuildError("sdist has no setup.py where expected")
    return src


# ------------------------------------------------------------------ official prebuilt wheel
def official_wheel(torch_version: str, torch_cuda: str, python=None, cxx11_abi: bool = True, platform_tag="linux_x86_64",
                   version: str = VERSION) -> tuple[str, str]:
    """(url, filename) of the wheel setup.py itself would look for, built with the same rules as upstream's get_wheel_url."""
    t = re.match(r"(\d+)\.(\d+)", torch_version)
    c = re.match(r"(\d+)", torch_cuda or "")
    if not t or not c:
        raise BuildError(f"cannot read torch {torch_version!r} / CUDA {torch_cuda!r}")
    cuda_major = int(c.group(1))
    if cuda_major not in (11, 12, 13):
        raise BuildError(f"no official wheels for CUDA {torch_cuda}")
    py = python or sys.version_info
    name = (f"causal_conv1d-{version}+cu{cuda_major}torch{t.group(1)}.{t.group(2)}cxx11abi{str(cxx11_abi).upper()}-"
            f"cp{py[0]}{py[1]}-cp{py[0]}{py[1]}-{platform_tag}.whl")
    return RELEASE_URL.format(tag=f"v{version}", name=name), name


def official_wheel_exists(url: str, opener=urllib.request.urlopen) -> bool:
    req = urllib.request.Request(url, method="HEAD")
    try:
        with opener(req, timeout=30) as r:
            return 200 <= getattr(r, "status", 200) < 400
    except (urllib.error.URLError, OSError):
        return False


# ------------------------------------------------------------------ nvcc from pip
CUDA13_PIP_PACKAGES = ("nvidia-cuda-nvcc", "nvidia-cuda-cccl", "nvidia-cuda-crt", "nvidia-nvvm", "nvidia-nvjitlink")


def nvcc_matches_torch(nvcc_release: str | None, torch_cuda: str) -> bool:
    """torch's cpp_extension raises when nvcc's CUDA major differs from the CUDA torch was built with."""
    if not nvcc_release:
        return False
    return nvcc_release.split(".")[0] == (torch_cuda or "").split(".")[0]


def installed_nvcc_release(run=subprocess.run, environ=None) -> str | None:
    environ = os.environ if environ is None else environ
    nvcc = os.path.join(environ["CUDA_HOME"], "bin", "nvcc") if environ.get("CUDA_HOME") else "nvcc"
    try:
        out = run([nvcc, "--version"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"release (\d+\.\d+)", out)
    return m.group(1) if m else None


def pip_toolchain_env(python: str, torch_cuda: str, run=subprocess.run) -> dict:
    """Install nvcc + the CUDA headers from PyPI (CUDA 13 only: they land under site-packages/nvidia/cu13) at the same
    CUDA minor as torch, and return the environment that makes torch's CUDAExtension use them. For a VM whose system
    toolkit is missing or older/newer than the torch wheel (Colab: torch+cu130 on a CUDA 12 image)."""
    major_minor = ".".join((torch_cuda or "").split(".")[:2])
    if major_minor.split(".")[0] != "13":
        raise BuildError(f"the pip toolchain is only wired for CUDA 13 (torch is built for CUDA {torch_cuda}); install a matching toolkit")
    run([python, "-m", "pip", "install", "-q", *[f"{p}=={major_minor}.*" for p in CUDA13_PIP_PACKAGES]], check=True)
    root = run([python, "-I", "-c", "import importlib.util as u, os; print(os.path.join(list(u.find_spec('nvidia').submodule_search_locations)[0], 'cu13'))"],
               capture_output=True, text=True, check=True).stdout.strip()
    if not os.path.isfile(os.path.join(root, "bin", "nvcc")):
        raise BuildError(f"pip installed no nvcc under {root}")
    lib64 = os.path.join(root, "lib64")
    if not os.path.exists(lib64) and os.path.isdir(os.path.join(root, "lib")):
        os.symlink("lib", lib64)   # torch links with -L$CUDA_HOME/lib64; the pip layout only has lib/
    cudart = os.path.join(root, "lib", "libcudart.so")
    if not os.path.exists(cudart) and os.path.exists(cudart + ".13"):
        os.symlink("libcudart.so.13", cudart)   # `-lcudart` needs the unversioned name; the wheel ships only libcudart.so.13
    inc = os.pathsep.join([os.path.join(root, "include", "cccl"), os.path.join(root, "include")])
    return {"CUDA_HOME": root, "PATH": os.path.join(root, "bin") + os.pathsep + os.environ.get("PATH", ""),
            "CPATH": inc + (os.pathsep + os.environ["CPATH"] if os.environ.get("CPATH") else ""),
            "CUDA_INC_PATH": os.path.join(root, "include", "cccl")}


# ------------------------------------------------------------------ build
def default_max_jobs(cpus: int | None = None, mem_gib: float | None = None) -> int:
    cpus = cpus or os.cpu_count() or 2
    if mem_gib is None:
        try:
            mem_gib = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
        except (ValueError, OSError, AttributeError):
            mem_gib = 16
    return max(1, min(cpus, int(mem_gib // 4), 8))   # an nvcc pass over these kernels peaks around 3-4 GiB


def say(msg: str) -> None:
    print(f"[causal-conv1d] {msg}", flush=True)


def run_checked(argv, **kw):
    say("$ " + " ".join(argv))
    return subprocess.run(argv, check=True, **kw)


def import_ok(python: str, run=subprocess.run) -> bool:
    res = run([python, "-I", "-c", IMPORT_CHECK], capture_output=True, text=True)
    say(("import check: " + res.stdout.strip()) if res.returncode == 0 else f"import check FAILED: {(res.stderr or '').strip()[-400:]}")
    return res.returncode == 0


def torch_info(python: str) -> tuple[str, str]:
    out = subprocess.run([python, "-I", "-c", "import torch; print(torch.__version__.split('+')[0], torch.version.cuda)"],
                         capture_output=True, text=True, check=True).stdout.split()
    return out[0], out[1]


def build_and_install(archs: list[str], *, python: str = sys.executable, sdist: str | None = None, install: bool = True,
                      wheel_dir: str | None = None, max_jobs: int | None = None, timeout: int = 3600,
                      extra_env: dict | None = None) -> float:
    """Patch, build, install. Returns the wall seconds of the pip build. Raises BuildError / CalledProcessError."""
    with tempfile.TemporaryDirectory(prefix="causal-conv1d-") as tmp:
        src = extract_sdist(read_verified_sdist(sdist), tmp)
        (src / "setup.py").write_text(patch_setup((src / "setup.py").read_text(), archs))
        env = dict(os.environ, CAUSAL_CONV1D_FORCE_BUILD="TRUE", MAX_JOBS=str(max_jobs or int(os.environ.get("MAX_JOBS") or 0) or default_max_jobs()),
                   TORCH_CUDA_ARCH_LIST=";".join(archs), **(extra_env or {}))
        say(f"building for {', '.join('sm_' + sm(a) for a in archs)} with MAX_JOBS={env['MAX_JOBS']}")
        t0 = time.time()
        if install:
            run_checked([python, "-m", "pip", "install", "--no-cache-dir", "--no-build-isolation", "--no-deps", "-v", str(src)], env=env, timeout=timeout)
        else:
            out = wheel_dir or str(Path(tmp, "wheels"))
            run_checked([python, "-m", "pip", "wheel", "--no-cache-dir", "--no-build-isolation", "--no-deps", "-w", out, str(src)], env=env, timeout=timeout)
        dt = time.time() - t0
    say(f"build took {dt:.0f}s for {len(archs)} architecture(s)")
    return dt


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--archs", help=f"e.g. 8.9 or 8.9;9.0 (default: ${ARCH_ENV}, then $TORCH_CUDA_ARCH_LIST, then nvidia-smi)")
    ap.add_argument("--python", default=sys.executable, help="interpreter of the venv that has torch (default: this one)")
    ap.add_argument("--try-official-wheel", action="store_true", help="install upstream's prebuilt wheel for this torch/CUDA/python if it exists")
    ap.add_argument("--pip-toolchain", choices=("auto", "always", "never"), default="auto",
                    help="install nvcc + CUDA headers from PyPI when the system nvcc is missing or its CUDA major differs from torch's "
                         "(CUDA 13 only; default auto)")
    ap.add_argument("--sdist", help="local copy of the pinned sdist instead of downloading it (still sha256 checked)")
    ap.add_argument("--no-install", action="store_true", help="build a wheel into --wheel-dir and stop (no import check)")
    ap.add_argument("--wheel-dir")
    ap.add_argument("--max-jobs", type=int)
    ap.add_argument("--timeout", type=int, default=3600)
    a = ap.parse_args(argv)
    try:
        archs, source = detect_archs() if not a.archs else (parse_archs(a.archs), "--archs")
        if not archs:
            raise BuildError("empty architecture list")
        say(f"architectures {archs} (from {source})")
        if a.try_official_wheel and not a.no_install:
            tv, cv = torch_info(a.python)
            url, name = official_wheel(tv, cv, cxx11_abi=True)
            if official_wheel_exists(url):
                say(f"installing the official prebuilt wheel {name}")
                run_checked([a.python, "-m", "pip", "install", "--no-deps", url])
                if import_ok(a.python):
                    return 0
                run_checked([a.python, "-m", "pip", "uninstall", "-y", "causal-conv1d"])
                say("the official wheel does not import here; building from source")
            else:
                say(f"no official wheel named {name}; building from source")
        extra_env = None
        if a.pip_toolchain != "never":
            _, tcuda = torch_info(a.python)
            if a.pip_toolchain == "always" or not nvcc_matches_torch(installed_nvcc_release(), tcuda):
                say(f"system nvcc {installed_nvcc_release()} does not match torch's CUDA {tcuda}: installing nvcc from PyPI")
                extra_env = pip_toolchain_env(a.python, tcuda)
        build_and_install(archs, python=a.python, sdist=a.sdist, install=not a.no_install, wheel_dir=a.wheel_dir,
                          max_jobs=a.max_jobs, timeout=a.timeout, extra_env=extra_env)
        if a.no_install:
            return 0
        return 0 if import_ok(a.python) else 1
    except BuildError as exc:
        say(f"ERROR: {exc}")
        return 2
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        say(f"ERROR: build failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
