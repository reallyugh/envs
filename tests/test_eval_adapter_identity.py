"""Adapter identity for resumed evals (scripts/eval_adapter_identity.py): one adapter per eval, checked before a resume."""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import eval_adapter_identity as eai  # noqa: E402


def _adapter(tmp_path, name, payload: bytes):
    d = tmp_path / name / "train" / "round_00" / "adapter"
    d.mkdir(parents=True)
    (d / "adapter_model.safetensors").write_bytes(payload)
    (d / "adapter_config.json").write_text('{"peft_type": "LORA", "r": 8, "lora_alpha": 16, "target_modules": ["q_proj"]}')
    return d


def test_write_then_verify_same_adapter_passes_and_records_round(tmp_path):
    a = _adapter(tmp_path, "r1", b"weights-A")
    ident = tmp_path / "r1" / "eval_after" / "round_00" / "adapter_identity.json"
    assert eai.main(["write", str(a), str(ident)]) == 0
    saved = yaml.safe_load(ident.read_text())
    assert saved["round"] == 0 and len(saved["sha256"]) == 64 and saved["adapter_path"] == str(a)
    assert eai.verify(a, ident, {})[0] == 0
    assert eai.main(["verify", str(a), str(ident)]) == 0


def test_a_different_adapter_is_refused_even_at_the_same_path_name(tmp_path):
    a, b = _adapter(tmp_path, "r1", b"weights-A"), _adapter(tmp_path, "r2", b"weights-B")
    ident = tmp_path / "id.json"
    eai.main(["write", str(a), str(ident)])
    rc, msg = eai.verify(b, ident, {})
    assert rc == 1 and "refusing to mix adapters" in msg
    assert eai.main(["verify", str(b), str(ident)]) == 1


def test_older_run_without_the_file_needs_the_explicit_override_and_it_is_logged(tmp_path):
    a = _adapter(tmp_path, "r1", b"weights-A")
    missing = tmp_path / "none.json"
    rc, msg = eai.verify(a, missing, {})
    assert rc == 3 and eai.OVERRIDE in msg
    rc, msg = eai.verify(a, missing, {eai.OVERRIDE: "1"})
    assert rc == 0 and "UNVERIFIED" in msg and "WARNING" in msg
    assert eai.verify(a, missing, {eai.OVERRIDE: "0"})[0] == 3

