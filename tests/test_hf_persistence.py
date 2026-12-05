"""Offline tests for the no-Drive training path: guard rules, secret scrubbing, HF sync, metrics."""

from __future__ import annotations

import csv
import json
import sys
import types
from pathlib import Path

import pytest

from pi_coevolve import hub_sync
from pi_coevolve.colab_sandbox import build_agent_env, scrub_secrets
from pi_coevolve.coevolve import CoevolutionState, RoundMetrics, write_metrics
from pi_coevolve.guard import evaluate_tool_call

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("cmd", [
    "ls /content/drive/MyDrive",
    "cat '/content/drive/MyDrive/notes.txt'",
    "find /content/gdrive -name '*.pdf'",
    "cat ~/.cache/huggingface/token",
    "cat /root/.cache/huggingface/stored_tokens",
    "ls ~/.huggingface",
    "huggingface-cli whoami",
    "hf auth list",
    "cat /proc/1/cmdline",
    "cat /proc/self/environ",
    "echo $OPENROUTER_API_KEY",
])
def test_guard_blocks_drive_and_credential_reads(cmd):
    assert evaluate_tool_call("bash", json.dumps({"command": cmd})), cmd


@pytest.mark.parametrize("cmd", [
    "python -m pytest -q",
    "cat app/drive_config.py",
    "grep -rn token app/",
    "ls /content/envs",
])
def test_guard_allows_ordinary_work(cmd):
    assert not evaluate_tool_call("bash", json.dumps({"command": cmd})), cmd


def test_agent_and_verifier_envs_have_no_secrets(tmp_path: Path):
    host = {"PATH": "/usr/bin", "HF_TOKEN": "x", "HUGGING_FACE_HUB_TOKEN": "x", "OPENROUTER_API_KEY": "x",
            "AWS_SECRET_ACCESS_KEY": "x", "GITHUB_TOKEN": "x", "LANG": "C.UTF-8", "COLAB_RELEASE_TAG": "r"}
    agent = build_agent_env(home=tmp_path, app_dir=tmp_path / "app", base_env=host)
    assert not {"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "OPENROUTER_API_KEY", "GITHUB_TOKEN"} & set(agent)
    verifier = scrub_secrets(host)
    assert set(verifier) == {"PATH", "LANG", "COLAB_RELEASE_TAG"}


def test_training_notebook_never_mounts_drive_or_exports_the_token():
    nb = json.loads((ROOT / "notebooks/colab_qwen38_27b_pi_coevolve.ipynb").read_text())
    code = "\n".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code")
    assert "drive.mount" not in code and "MyDrive" not in code
    assert 'os.environ["HF_TOKEN"]' not in code and "os.environ['HF_TOKEN']" not in code
    assert "print(_hf_token" not in code and "hub_sync.push" in code and "hub_sync.pull" in code


class FakeApi:
    def __init__(self, files):
        self.files, self.calls = files, []

    def create_repo(self, repo_id, **kw):
        self.calls.append(("create_repo", repo_id, kw))

    def list_repo_files(self, repo_id, **kw):
        return self.files

    def upload_folder(self, **kw):
        self.calls.append(("upload_folder", kw))


def _fake_hub(monkeypatch, api, downloads):
    mod = types.SimpleNamespace(HfApi=lambda token: api,
                                snapshot_download=lambda *a, **kw: downloads.append((a, kw)))
    monkeypatch.setitem(sys.modules, "huggingface_hub", mod)


def test_pull_creates_a_private_repo_and_skips_download_when_empty(monkeypatch, tmp_path):
    api, downloads = FakeApi([".gitattributes"]), []
    _fake_hub(monkeypatch, api, downloads)
    assert hub_sync.pull("u/r", tmp_path, "tok") is False
    assert api.calls[0] == ("create_repo", "u/r", {"repo_type": "model", "private": True, "exist_ok": True})
    assert downloads == []


def test_pull_restores_only_run_files(monkeypatch, tmp_path):
    api, downloads = FakeApi(["coevolution_state.json"]), []
    _fake_hub(monkeypatch, api, downloads)
    assert hub_sync.pull("u/r", tmp_path, "tok") is True
    (args, kw), = downloads
    assert kw["allow_patterns"] == list(hub_sync.ALLOW_PATTERNS) and kw["token"] == "tok"


def test_push_uploads_adapters_state_and_metrics_not_transcripts(monkeypatch, tmp_path):
    api = FakeApi([])
    _fake_hub(monkeypatch, api, [])
    hub_sync.push("u/r", tmp_path, "tok", "round 1")
    (_, kw), = [c for c in api.calls if c[0] == "upload_folder"]
    assert "round_*/adapter/*" in kw["allow_patterns"] and "metrics.csv" in kw["allow_patterns"]
    assert "**/traces.jsonl" in kw["ignore_patterns"] and kw["commit_message"] == "round 1"


def test_pull_and_push_refuse_without_a_token(monkeypatch):
    _fake_hub(monkeypatch, FakeApi([]), [])
    with pytest.raises(ValueError):
        hub_sync.push("u/r", ".", "", "x")


def test_metrics_table_has_one_row_per_round(tmp_path):
    s = CoevolutionState(model_name="Qwen/Qwen3.5-9B")
    for i, (pr, mr) in enumerate([(0.375, 0.4), (0.5, 0.55)]):
        s.history.append(RoundMetrics(i, None, 8, [], [], [], 0.4, 12.0, mean_reward=mr, pass_rate=pr))
    csv_path, md_path = write_metrics(s, tmp_path)
    rows = list(csv.DictReader(csv_path.open()))
    assert [r["rollouts_pass_rate"] for r in rows] == ["0.375", "0.5"] and rows[1]["round"] == "2"
    assert "Qwen/Qwen3.5-9B" in md_path.read_text() and "0.550" in md_path.read_text()


def test_state_files_from_before_the_new_fields_still_load(tmp_path):
    old = {"model_name": "m", "history": [{"round_index": 0, "adapter_path": None, "evaluated_tasks": 1,
            "qualified_tasks": [], "mastered_tasks": [], "unsolved_tasks": [], "mean_solve_rate": 0.0,
            "mean_tool_calls": None}]}
    p = tmp_path / "s.json"
    p.write_text(json.dumps(old))
    assert CoevolutionState.load(p).history[0].pass_rate is None


def test_qwen35_9b_config_is_bf16_lora_on_both_task_dirs():
    from pi_coevolve.config import load_recipe_config

    cfg = load_recipe_config(ROOT / "configs/colab_qwen35_9b.yaml")
    assert cfg.model["name"] == "Qwen/Qwen3.5-9B" and cfg.model["load_in_4bit"] is False
    assert not cfg.model["vllm_quantization"] and "--mamba-cache-mode" in cfg.model["vllm_extra_args"]
    assert cfg.lora["r"] == 32 and cfg.lora["alpha"] == 64
    assert set(cfg.lora["target_modules"].split(",")) == {"q_proj", "k_proj", "v_proj", "o_proj",
                                                          "gate_proj", "up_proj", "down_proj"}
    assert cfg.dataset["local_tasks_dirs"] == ["tasks", "envs/tasks/swe"] and "drive_root" not in cfg.coevolution


def test_lora_attachment_report_finds_layers_without_attention_lora():
    sys.path.insert(0, str(ROOT / "scripts"))
    from train_colab_qlora_grpo import lora_attachment_report

    names = ["model.layers.0.self_attn.q_proj.lora_A.default.weight", "model.layers.0.mlp.up_proj.lora_A.default.weight",
             "model.layers.1.mlp.up_proj.lora_A.default.weight", "model.layers.1.mlp.down_proj.lora_B.default.weight"]
    fake = types.SimpleNamespace(named_parameters=lambda: [(n, None) for n in names])
    rep = lora_attachment_report(fake)
    assert rep["count"] == 3 and rep["by_suffix"] == {"q_proj": 1, "up_proj": 2}
    assert rep["layers_without_attention_lora"] == [1]
