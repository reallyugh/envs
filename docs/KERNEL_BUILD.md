# Fast GDN kernels: causal-conv1d + flash-linear-attention

Qwen3.5 (4B, 9B, MoE) uses Gated DeltaNet layers. transformers takes the fast path only when **both** causal-conv1d (with its
compiled CUDA extension) and flash-linear-attention are importable and a GPU is visible; otherwise it logs "The fast path is
not available because one of the required library is not installed" and runs a PyTorch fallback several times slower
(the transformers warning above is the sign).

## Why `pip install causal-conv1d` never finished on a Colab L4

`causal-conv1d` 1.7.0 publishes only an sdist on PyPI. Its `setup.py` first looks for an upstream prebuilt wheel
(GitHub releases, named by CUDA major, torch major.minor, C++ ABI and Python tag) and, when there is none for your
combination, compiles from source with one hardcoded `-gencode` per architecture: sm_75, 80, 87, 90, 100, 120 and, with
nvcc >= 13, also 103, 110, 121. Nine nvcc passes over the same kernels. It never reads `TORCH_CUDA_ARCH_LIST`, so the usual
advice does nothing. (`tests/data/causal_conv1d_1.7.0_setup.py.fixture` is that file.)

## The fix: `scripts/runpod/build_causal_conv1d.py`

Stdlib-only. Downloads the pinned sdist (sha256 verified), rewrites the architecture block of `setup.py` to exactly the
architectures you name (AST-checked: it refuses to build if the block is not what it expects), builds with ninja, installs,
and runs an import check (torch first, then the compiled extension).

```
CAUSAL_CONV1D_ARCHS=8.9  python scripts/runpod/build_causal_conv1d.py --python $VENV/bin/python        # L4
CAUSAL_CONV1D_ARCHS=9.0  ...                                                                          # H100 / H200
CAUSAL_CONV1D_ARCHS="8.9;9.0" ...                                                                     # one image for both
python scripts/runpod/build_causal_conv1d.py --python $VENV/bin/python --try-official-wheel          # arch from nvidia-smi
```

Architecture sources, in order: `--archs`, `CAUSAL_CONV1D_ARCHS`, `TORCH_CUDA_ARCH_LIST`, `nvidia-smi`. `8.9`, `89` and
`sm_89` are the same. With none of them it exits 2 rather than silently building all nine. `--try-official-wheel` first
installs upstream's prebuilt wheel when the exact filename exists for this torch/CUDA/Python (it is the same URL
`setup.py` would try), and falls back to the source build if it is missing or does not import.

**nvcc.** torch's `CUDAExtension` refuses an nvcc whose CUDA major differs from torch's (Colab: torch+cu130 on a CUDA 12
image). When nvcc is missing or mismatched the script installs `nvidia-cuda-nvcc`, `-cccl`, `-crt`, `nvidia-nvvm` and
`-nvjitlink` at torch's CUDA minor (CUDA 13 only) from PyPI and points `CUDA_HOME`, `PATH`, `CPATH` at them; `--pip-toolchain
never` turns this off. Use the same minor for all of them: nvcc 13.5 headers against the 13.0 runtime fail with "CUDA compiler
and CUDA toolkit headers are incompatible".

## Build time

Measured in a CPU-only sandbox with no GPU: 2 vCPU, 7 GiB, `MAX_JOBS=2`, nvcc 13.0.88 from PyPI, torch 2.14.1+cu130,
Python 3.13, `pip wheel` of the patched 1.7.0 sdist (compile + link), one architecture per run:

| Architecture | GPU | Wall time |
|---|---|---|
| sm_89 | L4 | 370 s |
| sm_90 | H100 / H200 | 424 s |
| sm_100 | B200 | 419 s |

The three runs show about 400 s per architecture on 2 vCPU, so the unpatched nine-architecture build is estimated at 60 minutes
on this machine (not measured); that is consistent with the Colab build still running after 17 minutes on more cores. More
cores help until `MAX_JOBS` reaches the four translation units. The sm_89 wheel imports on CPU (`causal_conv1d_cuda`, with flash-linear-attention 0.6.1 and
transformers 5.24.1 installed).
Running the kernel needs a GPU and was not done.

## Prebuilt wheels

* **Upstream GitHub releases** (`Dao-AILab/causal-conv1d`, the URL `setup.py` guesses): could not be listed from this
  environment (GitHub is not reachable for that repository here), so whether a `cu13torch2.14cp313` wheel exists is unverified.
  The script probes the exact filename and falls back. The expectation is that one does not exist for torch 2.14.
* **PyPI**: sdist only.
* **Hugging Face `kernels-community/causal-conv1d`**: official builds for torch 2.7-2.12 (cu118-cu132), x86_64 and aarch64, but
  loaded through the `kernels` package as its own module, not as `import causal_conv1d`, and nothing for torch 2.14
  (Colab) or the 2.14.0 that vLLM 0.34.0 pins. Not used.
* Third-party wheel collections exist; they are unsigned binaries and are not used.

`tests/data/causal_conv1d_1.7.0_setup.py.fixture` is upstream's `setup.py`, unmodified (BSD-3-Clause, Copyright (c) 2024,
Tri Dao; see NOTICE).
