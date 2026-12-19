"""Offline tests for scripts/runpod/build_causal_conv1d.py (the arch-limited causal-conv1d build).

No network, no GPU, no nvcc, no torch: the real causal-conv1d 1.7.0 setup.py is kept as a fixture and patched as text.
"""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "runpod" / "build_causal_conv1d.py"
SETUP_FIXTURE = ROOT / "tests" / "data" / "causal_conv1d_1.7.0_setup.py.fixture"
UPSTREAM_ARCHS = ["75", "80", "87", "90", "100", "120", "103", "110", "121"]   # what an unpatched nvcc 13 build compiles


@pytest.fixture()
def bc():
    spec = importlib.util.spec_from_file_location("build_causal_conv1d_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def upstream():
    return SETUP_FIXTURE.read_text()


# ------------------------------------------------------------------ architecture parsing
@pytest.mark.parametrize("text,want", [
    ("8.9", ["8.9"]), ("sm_89", ["8.9"]), ("89", ["8.9"]), ("compute_89", ["8.9"]), ("SM_90", ["9.0"]),
    ("100", ["10.0"]), ("sm_100", ["10.0"]), ("10.0", ["10.0"]), ("120", ["12.0"]),
    ("8.9;9.0", ["8.9", "9.0"]), ("8.9, 9.0 8.9", ["8.9", "9.0"]), ("", []),
])
def test_parse_archs(bc, text, want):
    assert bc.parse_archs(text) == want


@pytest.mark.parametrize("bad", ["sm_90a", "x", "9", "8.99", "native"])
def test_parse_archs_rejects_what_it_cannot_prove(bc, bad):
    with pytest.raises(bc.BuildError):
        bc.parse_archs(bad)


def test_gencode_flags(bc):
    assert bc.gencode_flags(["8.9", "10.0"]) == ["-gencode", "arch=compute_89,code=sm_89", "-gencode", "arch=compute_100,code=sm_100"]


def test_detect_archs_prefers_the_explicit_variable_then_torch_list_then_the_gpu(bc):
    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("nvidia-smi must not run"))
    assert bc.detect_archs({"CAUSAL_CONV1D_ARCHS": "sm_89", "TORCH_CUDA_ARCH_LIST": "9.0"}, run=boom) == (["8.9"], "CAUSAL_CONV1D_ARCHS")
    assert bc.detect_archs({"TORCH_CUDA_ARCH_LIST": "8.0;9.0+PTX"}, run=boom) == (["8.0", "9.0"], "TORCH_CUDA_ARCH_LIST")
    smi = lambda *a, **k: subprocess.CompletedProcess(a, 0, "8.9\n8.9\n", "")
    assert bc.detect_archs({}, run=smi) == (["8.9"], "nvidia-smi")


def test_detect_archs_refuses_to_guess(bc):
    gone = lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("nvidia-smi"))
    with pytest.raises(bc.BuildError, match="CAUSAL_CONV1D_ARCHS"):
        bc.detect_archs({}, run=gone)


# ------------------------------------------------------------------ setup.py patch (the real 1.7.0 file)
def test_fixture_is_the_pinned_release_and_has_the_hardcoded_list(bc, upstream):
    assert 'cc_flag.append("arch=compute_75,code=sm_75")' in upstream and "TORCH_CUDA_ARCH_LIST" not in upstream
    assert bc.requested_archs_in(upstream) == UPSTREAM_ARCHS      # nine -gencode targets, none of them configurable


@pytest.mark.parametrize("archs", [["8.9"], ["9.0"], ["10.0"], ["8.9", "9.0"]])
def test_patch_leaves_exactly_the_requested_targets(bc, upstream, archs):
    out = bc.patch_setup(upstream, archs)
    assert bc.requested_archs_in(out) == [a.replace(".", "") for a in archs]
    assert out.count("-gencode") == len(archs)
    compile(out, "setup.py", "exec")


def test_patch_keeps_everything_else(bc, upstream):
    out = bc.patch_setup(upstream, ["8.9"])
    for kept in ('cc_flag.append("-DBUILD_PYTHON_PACKAGE")', "--use_fast_math", "--expt-relaxed-constexpr", 'name="causal_conv1d_cuda"',
                 'FORCE_BUILD = os.getenv("CAUSAL_CONV1D_FORCE_BUILD"', "def get_wheel_url", "csrc/causal_conv1d_fwd.cu"):
        assert kept in out
    assert "if bare_metal_version >= Version(" in out                    # the guards stay; their bodies become `pass`
    assert "cc_flag = [] if HIP_BUILD else ['-gencode', 'arch=compute_89,code=sm_89']" in out
    assert len(out.splitlines()) == len(upstream.splitlines())          # no line moved


def test_patched_cc_flag_is_empty_on_rocm_and_the_requested_list_on_cuda(bc, upstream):
    out = bc.patch_setup(upstream, ["8.9", "9.0"])
    line = next(l for l in out.splitlines() if l.strip().startswith("cc_flag = "))
    for hip, want in ((True, []), (False, ["-gencode", "arch=compute_89,code=sm_89", "-gencode", "arch=compute_90,code=sm_90"])):
        scope = {"HIP_BUILD": hip}
        exec(line.strip(), scope)
        assert scope["cc_flag"] == want


def test_patch_refuses_a_setup_it_does_not_understand(bc, upstream):
    with pytest.raises(bc.BuildError):
        bc.patch_setup("cc_flag = []\nprint(1)\n", ["8.9"])                                    # no architecture appends
    with pytest.raises(bc.BuildError, match="initializer"):
        bc.patch_setup(upstream.replace("cc_flag = []", 'cc_flag = ["-O3"]'), ["8.9"])
    with pytest.raises(bc.BuildError, match="mutation"):
        bc.patch_setup(upstream.replace('cc_flag.append("-gencode")', "cc_flag.append(flag)", 1), ["8.9"])
    with pytest.raises(bc.BuildError):
        bc.patch_setup(upstream, [])


# ------------------------------------------------------------------ sdist handling
def make_sdist(setup_text: str, extra=()):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data in [("causal_conv1d-1.7.0/setup.py", setup_text.encode()), *extra]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_sdist_must_match_the_pinned_hash(bc, tmp_path):
    f = tmp_path / "s.tgz"
    f.write_bytes(make_sdist("x"))
    with pytest.raises(bc.BuildError, match="SHA256"):
        bc.read_verified_sdist(str(f))
    assert bc.read_verified_sdist(str(f), sha256=hashlib.sha256(f.read_bytes()).hexdigest()) == f.read_bytes()


def test_extract_refuses_path_traversal(bc, tmp_path):
    with pytest.raises(bc.BuildError, match="unsafe"):
        bc.extract_sdist(make_sdist("x", [("../evil.py", b"1")]), tmp_path)


def test_build_patches_the_sdist_then_runs_pip_with_force_build_and_the_arch_list(bc, upstream, tmp_path, monkeypatch):
    f = tmp_path / "s.tgz"
    f.write_bytes(make_sdist(upstream))
    monkeypatch.setattr(bc, "SDIST_SHA256", hashlib.sha256(f.read_bytes()).hexdigest())
    seen = {}

    def fake_run(argv, **kw):
        src = Path(argv[-1])
        seen.update(argv=argv, env=kw["env"], setup=(src / "setup.py").read_text())
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(bc, "run_checked", fake_run)
    dt = bc.build_and_install(["8.9"], python="/venv/bin/python", sdist=str(f), max_jobs=3)
    assert dt >= 0
    assert seen["argv"][:3] == ["/venv/bin/python", "-m", "pip"] and "--no-build-isolation" in seen["argv"] and "--no-deps" in seen["argv"]
    assert seen["env"]["CAUSAL_CONV1D_FORCE_BUILD"] == "TRUE"      # without it setup.py would download a wheel (or build all archs)
    assert seen["env"]["TORCH_CUDA_ARCH_LIST"] == "8.9" and seen["env"]["MAX_JOBS"] == "3"
    assert bc.requested_archs_in(seen["setup"]) == ["89"]


def test_no_install_builds_a_wheel_instead(bc, upstream, tmp_path, monkeypatch):
    f = tmp_path / "s.tgz"
    f.write_bytes(make_sdist(upstream))
    monkeypatch.setattr(bc, "SDIST_SHA256", hashlib.sha256(f.read_bytes()).hexdigest())
    calls = []
    monkeypatch.setattr(bc, "run_checked", lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0))
    bc.build_and_install(["9.0"], sdist=str(f), install=False, wheel_dir=str(tmp_path / "w"))
    assert calls[0][3] == "wheel" and calls[0][calls[0].index("-w") + 1] == str(tmp_path / "w")


# ------------------------------------------------------------------ official wheel
def test_official_wheel_name_follows_upstream_get_wheel_url(bc):
    url, name = bc.official_wheel("2.14.1+cu130", "13.0", python=(3, 13))
    assert name == "causal_conv1d-1.7.0+cu13torch2.14cxx11abiTRUE-cp313-cp313-linux_x86_64.whl"
    assert url == f"https://github.com/Dao-AILab/causal-conv1d/releases/download/v1.7.0/{name}"
    assert bc.official_wheel("2.9.1", "12.8", python=(3, 12), cxx11_abi=False)[1] == \
        "causal_conv1d-1.7.0+cu12torch2.9cxx11abiFALSE-cp312-cp312-linux_x86_64.whl"
    with pytest.raises(bc.BuildError):
        bc.official_wheel("2.14.1", "14.0")


def test_official_wheel_probe(bc):
    class R:
        def __init__(self, status): self.status = status
        def __enter__(self): return self
        def __exit__(self, *a): return False

    assert bc.official_wheel_exists("https://x/w.whl", opener=lambda req, timeout: R(200))
    def gone(req, timeout):
        raise bc.urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
    assert not bc.official_wheel_exists("https://x/w.whl", opener=gone)


# ------------------------------------------------------------------ toolchain and parallelism
def test_nvcc_must_share_torchs_cuda_major(bc):
    assert bc.nvcc_matches_torch("13.0", "13.0") and bc.nvcc_matches_torch("13.5", "13.0")
    assert not bc.nvcc_matches_torch("12.8", "13.0") and not bc.nvcc_matches_torch(None, "13.0")


def test_installed_nvcc_release_parses_version_output(bc):
    out = "nvcc: NVIDIA (R) Cuda compiler driver\nCuda compilation tools, release 13.0, V13.0.88\n"
    assert bc.installed_nvcc_release(run=lambda *a, **k: subprocess.CompletedProcess(a, 0, out, ""), environ={}) == "13.0"
    assert bc.installed_nvcc_release(run=lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError()), environ={}) is None


def test_pip_toolchain_env_points_torch_at_the_pip_nvcc(bc, tmp_path):
    root = tmp_path / "nvidia" / "cu13"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "nvcc").write_text("")
    (root / "lib").mkdir()
    (root / "lib" / "libcudart.so.13").write_text("")
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, str(root) + "\n", "")

    env = bc.pip_toolchain_env("/venv/bin/python", "13.0", run=run)
    assert env["CUDA_HOME"] == str(root) and env["PATH"].startswith(str(root / "bin"))
    assert str(root / "include" / "cccl") in env["CPATH"] and (root / "lib64").is_symlink()
    assert (root / "lib" / "libcudart.so").is_symlink()        # `-lcudart` in torch's link line
    assert "nvidia-cuda-nvcc==13.0.*" in calls[0] and "nvidia-cuda-cccl==13.0.*" in calls[0]
    with pytest.raises(bc.BuildError, match="CUDA 13"):
        bc.pip_toolchain_env("/venv/bin/python", "12.8", run=run)


def test_default_max_jobs_is_bounded_by_memory_and_cpus(bc):
    assert bc.default_max_jobs(cpus=2, mem_gib=7) == 1
    assert bc.default_max_jobs(cpus=12, mem_gib=51) == 8
    assert bc.default_max_jobs(cpus=4, mem_gib=64) == 4
    assert bc.default_max_jobs(cpus=1, mem_gib=1) == 1


# ------------------------------------------------------------------ CLI
def test_main_exit_codes(bc, monkeypatch, capsys):
    monkeypatch.delenv("CAUSAL_CONV1D_ARCHS", raising=False)
    monkeypatch.delenv("TORCH_CUDA_ARCH_LIST", raising=False)
    monkeypatch.setattr(bc.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("nvidia-smi")))
    assert bc.main([]) == 2 and "CAUSAL_CONV1D_ARCHS" in capsys.readouterr().out      # no arch: never silently build all nine
    assert bc.main(["--archs", "sm_90a"]) == 2
    built = []
    monkeypatch.setattr(bc, "build_and_install", lambda archs, **kw: built.append((archs, kw["install"])) or 1.0)
    monkeypatch.setattr(bc, "import_ok", lambda py, **k: False)
    assert bc.main(["--archs", "8.9", "--pip-toolchain", "never"]) == 1 and built == [(["8.9"], True)]   # built but does not import
    monkeypatch.setattr(bc, "import_ok", lambda py, **k: True)
    assert bc.main(["--archs", "8.9", "--pip-toolchain", "never"]) == 0


def test_main_installs_the_official_wheel_when_it_exists_and_imports(bc, monkeypatch):
    monkeypatch.setattr(bc, "torch_info", lambda py: ("2.14.1", "13.0"))
    monkeypatch.setattr(bc, "official_wheel_exists", lambda url, **k: True)
    ran = []
    monkeypatch.setattr(bc, "run_checked", lambda argv, **kw: ran.append(argv) or subprocess.CompletedProcess(argv, 0))
    monkeypatch.setattr(bc, "import_ok", lambda py, **k: True)
    monkeypatch.setattr(bc, "build_and_install", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not build")))
    assert bc.main(["--archs", "8.9", "--try-official-wheel"]) == 0
    assert ran and ran[0][-1].startswith("https://github.com/Dao-AILab/causal-conv1d/releases/download/v1.7.0/")


def test_script_is_stdlib_only(bc):
    tree = ast.parse(SCRIPT.read_text())
    mods = {n.names[0].name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import)} | \
           {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert mods <= set(sys.stdlib_module_names) | {"__future__"}, mods
