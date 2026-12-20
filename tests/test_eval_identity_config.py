"""scripts/eval_adapter_identity.py: the identity covers adapter_config.json, not only the weights.

The same adapter_model.safetensors with another lora_alpha is another policy: a resumed eval must not mix their trials. An identity
written before config_sha256 existed is refused unless the legacy override is given."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import eval_adapter_identity as eai  # noqa: E402

CFG = {"peft_type": "LORA", "base_model_name_or_path": "Qwen/Qwen3.5-4B", "r": 8, "lora_alpha": 16,
       "target_modules": ["q_proj", "v_proj"], "inference_mode": True}


def _adapter(tmp_path, name="a", weights=b"weights-A", **cfg):
    d = tmp_path / name / "train" / "round_00" / "adapter"
    d.mkdir(parents=True)
    (d / "adapter_model.safetensors").write_bytes(weights)
    (d / "adapter_config.json").write_text(json.dumps({**CFG, **cfg}))
    return d


def _set_cfg(d, **kw):
    c = json.loads((d / "adapter_config.json").read_text())
    c.update(kw)
    (d / "adapter_config.json").write_text(json.dumps(c, indent=4))


def _write(d, tmp_path):
    ident = tmp_path / "eval_after" / "adapter_identity.json"
    assert eai.main(["write", str(d), str(ident)]) == 0
    return ident


def test_identity_records_a_config_digest(tmp_path):
    d = _adapter(tmp_path)
    rec = json.loads(_write(d, tmp_path).read_text())
    assert len(rec["config_sha256"]) == 64 and len(rec["sha256"]) == 64
    assert eai.verify(d, tmp_path / "eval_after" / "adapter_identity.json", {})[0] == 0


def test_config_only_change_fails_verify(tmp_path):
    d = _adapter(tmp_path)
    ident = _write(d, tmp_path)
    _set_cfg(d, lora_alpha=32)                                   # weights unchanged, alpha 16 -> 32
    rc, msg = eai.verify(d, ident, {})
    assert rc == 1 and "different config" in msg
    assert eai.main(["verify", str(d), str(ident)]) == 1
    # the unverified-adapter override is about a MISSING identity; it never excuses a mismatch
    assert eai.verify(d, ident, {eai.OVERRIDE: "1", eai.LEGACY_OVERRIDE: "1"})[0] == 1


def test_digest_ignores_noise_and_key_order_but_not_policy(tmp_path):
    d = _adapter(tmp_path)
    base = eai.config_digest(d)
    _set_cfg(d, target_modules=["v_proj", "q_proj"], inference_mode=False)   # set order and the inference flag: same policy
    assert eai.config_digest(d) == base
    (d / "adapter_config.json").write_text(json.dumps(dict(reversed(list(json.loads((d / "adapter_config.json").read_text()).items())))))
    assert eai.config_digest(d) == base
    for change in ({"r": 16}, {"target_modules": ["q_proj"]}, {"base_model_name_or_path": "Qwen/Qwen3.5-9B"}, {"use_rslora": True}):
        e = _adapter(tmp_path, name=f"x{len(list(tmp_path.iterdir()))}", **change)
        assert eai.config_digest(e) != base, change


def test_missing_config_never_verifies(tmp_path):
    d = _adapter(tmp_path)
    ident = _write(d, tmp_path)
    (d / "adapter_config.json").unlink()
    assert eai.identity(d)["config_sha256"] is None
    assert eai.verify(d, ident, {})[0] == 1


def test_legacy_identity_is_refused_without_the_override(tmp_path):
    d = _adapter(tmp_path)
    ident = _write(d, tmp_path)
    rec = json.loads(ident.read_text())
    rec.pop("config_sha256")                                     # what identities written before this change hold
    ident.write_text(json.dumps(rec))
    rc, msg = eai.verify(d, ident, {})
    assert rc == 4 and eai.LEGACY_OVERRIDE in msg and "fresh eval" in msg
    assert eai.main(["verify", str(d), str(ident)]) == 4
    rc, msg = eai.verify(d, ident, {eai.LEGACY_OVERRIDE: "1"})
    assert rc == 0 and "UNVERIFIED" in msg
    assert eai.verify(d, ident, {}, allow_legacy=True)[0] == 0
    assert eai.main(["verify", eai.LEGACY_FLAG, str(d), str(ident)]) == 0
    assert eai.main(["write", eai.LEGACY_FLAG, str(d), str(ident)]) == 2
    # the legacy override still checks the weights
    e = _adapter(tmp_path, name="b", weights=b"weights-B")
    assert eai.verify(e, ident, {eai.LEGACY_OVERRIDE: "1"})[0] == 1
