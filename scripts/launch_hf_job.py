#!/usr/bin/env python3
"""2xGPU Launcher for Qwen/Qwen3.8-27B + Pi AsyncGRPO (GCP 2xGPU VM or Hugging Face Jobs).

Upgrade path once GCP free credits (e.g. 2xH100 / 2xB200) or HF Jobs are available.
Starts all three co-located processes on one 2-GPU host for fast NCCL LoRA weight sync:
  - CPU:   `openenv harbor serve` (Harbor dataset + capture proxy)
  - GPU 0: `vllm serve Qwen/Qwen3.8-27B --enable-lora --max-lora-rank 32 --mamba-cache-mode align
            --return-tokens-as-token-ids --logprobs-mode processed_logprobs`
  - GPU 1: `scripts/train_async_grpo_pi.py` (TRL `HarnessAsyncGRPOTrainer`)
"""

from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import time
import urllib.request

_CHILDREN: list[subprocess.Popen] = []


def _spawn(cmd: list[str], log_path: pathlib.Path | None, env: dict[str, str] | None = None) -> subprocess.Popen:
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        out = log_path.open("w", encoding="utf-8")
    else:
        out = None
    proc = subprocess.Popen(
        cmd,
        stdout=out,
        stderr=subprocess.STDOUT,
        env={**os.environ, **(env or {})},
        start_new_session=True,
    )
    _CHILDREN.append(proc)
    return proc


def _cleanup() -> None:
    for proc in reversed(_CHILDREN):
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=20)
            except Exception:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except Exception:
                    pass


def _wait_health(url: str, proc: subprocess.Popen, timeout_s: float = 1200.0) -> None:
    start = time.monotonic()
    while time.monotonic() - start < timeout_s:
        if proc.poll() is not None:
            raise RuntimeError(f"Process exited {proc.returncode} before {url} became healthy")
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                if r.status == 200:
                    return
        except Exception:
            pass
        time.sleep(5)
    raise RuntimeError(f"Timed out waiting for {url}")


def parse_args() -> tuple[argparse.Namespace, list[str]]:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", default="Qwen/Qwen3.8-27B")
    p.add_argument("--split", default="tasks", help="Local Harbor tasks dir or HF Hub Harbor dataset")
    p.add_argument("--harness", default="pi")
    p.add_argument("--sandbox", default="docker", help="`docker` on GCP VM, or `hf-sandbox`/`e2b`")
    p.add_argument("--expose", default="direct", help="`direct` for local Docker, `gradio`/`cloudflare` for remote sandboxes")
    p.add_argument("--vllm-device", default="0")
    p.add_argument("--train-device", default="1")
    p.add_argument("--vllm-port", type=int, default=8000)
    p.add_argument("--server-port", type=int, default=8200)
    p.add_argument("--capture-port", type=int, default=8300)
    p.add_argument("--max-concurrent-rollouts", type=int, default=64)
    p.add_argument("--max-model-len", type=int, default=131072)
    p.add_argument("--logs-dir", type=pathlib.Path, default=pathlib.Path("runs/logs"))
    return p.parse_known_args()


def main() -> int:
    args, forwarded = parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    signal.signal(signal.SIGINT, lambda *_: sys.exit(130))

    for tool in ("openenv", "vllm"):
        if shutil.which(tool) is None:
            raise RuntimeError(f"`{tool}` is not on PATH. Install extras: pip install -e '.[harbor,train]'")

    try:
        vllm_url = f"http://127.0.0.1:{args.vllm_port}"
        vllm_cmd = [
            "vllm",
            "serve",
            args.model,
            "--host",
            "0.0.0.0",
            "--port",
            str(args.vllm_port),
            "--trust-remote-code",
            "--language-model-only",
            "--enable-prefix-caching",
            "--mamba-cache-mode",
            "align",
            "--enable-lora",
            "--max-lora-rank",
            "32",
            "--max-model-len",
            str(args.max_model_len),
            "--enable-auto-tool-choice",
            "--tool-call-parser",
            "qwen3_xml",
            "--reasoning-parser",
            "qwen3",
            "--default-chat-template-kwargs",
            '{"enable_thinking": false}',
            "--return-tokens-as-token-ids",
            "--logprobs-mode",
            "processed_logprobs",
            "--gpu-memory-utilization",
            "0.9",
            "--weight-transfer-config",
            '{"backend":"nccl"}',
        ]
        print("[launcher] starting vLLM on GPU", args.vllm_device)
        vllm_proc = _spawn(
            vllm_cmd,
            args.logs_dir / "vllm.log",
            env={"CUDA_VISIBLE_DEVICES": args.vllm_device, "VLLM_SERVER_DEV_MODE": "1"},
        )
        _wait_health(f"{vllm_url}/health", vllm_proc)

        server_cmd = [
            "openenv",
            "harbor",
            "serve",
            "--llm-url",
            vllm_url,
            "--dataset",
            args.split,
            "--port",
            str(args.server_port),
            "--capture-port",
            str(args.capture_port),
            "--expose",
            args.expose,
        ]
        print("[launcher] starting openenv harbor serve ...")
        server_proc = _spawn(
            server_cmd,
            args.logs_dir / "openenv-server.log",
            env={"MAX_CONCURRENT_ENVS": str(args.max_concurrent_rollouts + 2)},
        )
        _wait_health(f"http://127.0.0.1:{args.server_port}/health", server_proc, timeout_s=300.0)

        train_cmd = [
            sys.executable,
            str(pathlib.Path("scripts/train_async_grpo_pi.py").resolve()),
            "--server",
            f"http://127.0.0.1:{args.server_port}",
            "--vllm-url",
            vllm_url,
            "--model",
            args.model,
            "--split",
            args.split,
            "--harness",
            args.harness,
            "--sandbox",
            args.sandbox,
            "--max-concurrent-rollouts",
            str(args.max_concurrent_rollouts),
            *forwarded,
        ]
        print("[launcher] starting AsyncGRPO trainer on GPU", args.train_device)
        rc = _spawn(train_cmd, None, env={"CUDA_VISIBLE_DEVICES": args.train_device}).wait()
        return rc
    finally:
        _cleanup()


if __name__ == "__main__":
    sys.exit(main())
