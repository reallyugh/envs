"""Persist a training run to a private Hugging Face model repo instead of Google Drive.

Mounting Google Drive in Colab exposes the user's whole My Drive to everything in the runtime,
including the agent's shell during rollouts. These helpers keep checkpoints, the coevolution
state and per-round metrics in one private Hugging Face repo instead.

The token is always passed in as an argument. Callers should keep it in the notebook kernel's
memory only: never in ``os.environ`` (the verifier and child processes can read the
environment), on a command line (visible in ``/proc/<pid>/cmdline``) or in a file.

    from pi_coevolve import hub_sync
    hub_sync.pull("user/envs-grpo-runs", "runs/colab_coevolve", token)
    ...run a round...
    hub_sync.push("user/envs-grpo-runs", "runs/colab_coevolve", token, "round 1")
"""

from __future__ import annotations

from pathlib import Path

# Pushed after every round: adapters, the resumable state and metrics. Everything else in the
# work dir (vLLM logs, raw traces with full transcripts, caches) stays on the VM.
ALLOW_PATTERNS: tuple[str, ...] = (
    "coevolution_state.json",
    "metrics.csv",
    "metrics.md",
    "round_*/adapter/*",
    "round_*/train_metrics.json",
    "round_*/lora_modules.json",
)
IGNORE_PATTERNS: tuple[str, ...] = ("**/__pycache__/**", "**/.cache/**", "**/*.log", "**/traces.jsonl")


def _api(token: str):
    from huggingface_hub import HfApi

    if not token:
        raise ValueError("a Hugging Face token is required")
    return HfApi(token=token)


def ensure_repo(repo_id: str, token: str) -> None:
    """Create ``repo_id`` as a private model repo if it doesn't exist yet."""
    _api(token).create_repo(repo_id, repo_type="model", private=True, exist_ok=True)


def pull(repo_id: str, local_dir: str | Path, token: str) -> bool:
    """Download the run's saved files into ``local_dir``. Returns True if anything was restored."""
    from huggingface_hub import snapshot_download

    api = _api(token)
    ensure_repo(repo_id, token)
    files = [f for f in api.list_repo_files(repo_id, repo_type="model") if f != ".gitattributes"]
    if not files:
        return False
    Path(local_dir).mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id, repo_type="model", local_dir=str(local_dir), token=token,
                      allow_patterns=list(ALLOW_PATTERNS))
    return True


def push(repo_id: str, local_dir: str | Path, token: str, message: str) -> None:
    """Upload adapters, state and metrics from ``local_dir`` as one commit."""
    api = _api(token)
    ensure_repo(repo_id, token)
    api.upload_folder(repo_id=repo_id, repo_type="model", folder_path=str(local_dir),
                      commit_message=message, allow_patterns=list(ALLOW_PATTERNS),
                      ignore_patterns=list(IGNORE_PATTERNS))
