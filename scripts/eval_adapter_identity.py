#!/usr/bin/env python3
"""Which adapter produced the saved eval trials: write it next to them, and check it before resuming them.

A resumed eval (`resume_eval_trials`) reuses the trials already in eval_after/round_00/traces.jsonl and runs only the
missing ones. If RESUME_ADAPTER_ROUND (an env setting, not part of the compared configs) changed between the runs, the
two halves would come from different adapters. So the evaluated adapter's identity (path, round, sha256 of
adapter_model.safetensors, and config_sha256: a canonical digest of adapter_config.json) is stored in adapter_identity.json
beside the traces, and a resume refuses unless the selected adapter has the same weights AND the same config. The config
counts because the same weights with another lora_alpha (or rank, target_modules, use_rslora) are a
different policy.

config_sha256 (config_digest below): sha256 of adapter_config.json re-serialised with sorted keys and no whitespace, with
  - dropped (noise, not policy): inference_mode (PEFT flips it when an adapter is loaded for inference and saved again);
  - normalised: target_modules / exclude_modules lists are sorted (PEFT keeps them as a set, so the saved order varies);
  - everything else kept, including base_model_name_or_path and revision (when unsure, a key counts as identity).
  A missing or unreadable adapter_config.json gives config_sha256 None, which never verifies.

  eval_adapter_identity.py write  <adapter dir> <identity json>
  eval_adapter_identity.py write-complete <adapter dir> <identity json>
      (--stop-after-train) first proves the adapter is whole: adapter_config.json parses and names target_modules; the
      safetensors header parses, every tensor's byte range lies inside the file and the last one ends exactly at the end of
      the file (a truncated upload or a half-written save fails); there are LoRA A and B tensors, and, when the trainer's
      ../lora_modules.json is there, exactly 2 x its module count. Exit 1 (nothing written) if not, and ALWAYS for a
      PARTIAL adapter (partial_adapter.json beside the weights, src/pi_coevolve/partial_adapter.py): a partial adapter never
      gets an adapter_identity.json with complete tensors.
  eval_adapter_identity.py write on a partial adapter records "partial": <its partial_adapter.json> in the identity, so the
      eval trials say which partial adapter (and how partial) they came from.
  eval_adapter_identity.py verify [--allow-legacy-identity] <adapter dir> <identity json of the run being resumed>
      exit 0 match; 1 mismatch (weights or config); 3 no identity file (older run): exit 0 only with
      RESUME_EVAL_ALLOW_UNVERIFIED_ADAPTER=1; 4 a LEGACY identity (written before config_sha256 existed): the weights match but
      nothing proves the config does, so it is refused unless RESUME_EVAL_ALLOW_LEGACY_IDENTITY=1 (or --allow-legacy-identity),
      which still requires the weights to match. Otherwise start a fresh eval (a new run, no resume).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import sys
from pathlib import Path

NAME = "adapter_identity.json"
PARTIAL_MARKER = "partial_adapter.json"   # mirrors pi_coevolve.partial_adapter.MARKER (this script runs without the package)
OVERRIDE = "RESUME_EVAL_ALLOW_UNVERIFIED_ADAPTER"
LEGACY_OVERRIDE = "RESUME_EVAL_ALLOW_LEGACY_IDENTITY"
LEGACY_FLAG = "--allow-legacy-identity"
CONFIG_NOISE_KEYS = frozenset({"inference_mode"})                  # not policy: see the module docstring
CONFIG_SET_KEYS = frozenset({"target_modules", "exclude_modules"})  # PEFT sets: saved order is arbitrary


def canonical_config(cfg: dict) -> dict:
    out = {k: v for k, v in cfg.items() if k not in CONFIG_NOISE_KEYS}
    for k in CONFIG_SET_KEYS:
        v = out.get(k)
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            out[k] = sorted(v)
    return out


def config_digest(adapter: Path) -> str | None:
    """sha256 of the canonical adapter_config.json; None if it is missing, unreadable or not a JSON object."""
    try:
        cfg = json.loads((Path(adapter) / "adapter_config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict):
        return None
    blob = json.dumps(canonical_config(cfg), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def identity(adapter: Path) -> dict:
    w = Path(adapter) / "adapter_model.safetensors"
    h = hashlib.sha256()
    with open(w, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    m = re.search(r"round_(\d+)", str(Path(adapter).resolve()))
    out = {"adapter_path": str(adapter), "round": int(m.group(1)) if m else None, "sha256": h.hexdigest(),
           "config_sha256": config_digest(adapter)}
    marker = Path(adapter) / PARTIAL_MARKER
    if marker.exists():
        try:
            out["partial"] = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            out["partial"] = {"complete": False, "unreadable": True}
    return out


def completeness(adapter: Path) -> tuple[list[str], dict]:
    """(problems, info) for a saved PEFT adapter directory. Reads only the safetensors header, not the weights."""
    adapter = Path(adapter)
    problems: list[str] = []
    info: dict = {}
    try:
        cfg = json.loads((adapter / "adapter_config.json").read_text(encoding="utf-8"))
        targets = cfg.get("target_modules")
        info["target_modules"] = sorted(targets) if isinstance(targets, list) else targets
        if not targets:
            problems.append("adapter_config.json names no target_modules")
    except (OSError, json.JSONDecodeError) as exc:
        problems.append(f"adapter_config.json unreadable ({type(exc).__name__})")
    w = adapter / "adapter_model.safetensors"
    try:
        size = w.stat().st_size
        with open(w, "rb") as f:
            (hlen,) = struct.unpack("<Q", f.read(8))
            if hlen <= 0 or 8 + hlen > size:
                raise ValueError(f"header length {hlen} does not fit a {size} byte file")
            header = json.loads(f.read(hlen))
        tensors = {k: v for k, v in header.items() if k != "__metadata__"}
        data = size - 8 - hlen
        ends = [int(v["data_offsets"][1]) for v in tensors.values()]
        bad = [k for k, v in tensors.items() if not 0 <= int(v["data_offsets"][0]) <= int(v["data_offsets"][1]) <= data]
        info.update({"tensors": len(tensors), "bytes": size,
                     "lora_a": sum(1 for k in tensors if ".lora_A" in k), "lora_b": sum(1 for k in tensors if ".lora_B" in k)})
        if bad:
            problems.append(f"{len(bad)} tensor(s) point outside the file, e.g. {bad[0]}: the file is truncated")
        if not tensors:
            problems.append("adapter_model.safetensors holds no tensors")
        elif max(ends) != data:
            problems.append(f"the tensors end at byte {max(ends)} of a {data} byte data section: truncated or padded file")
        if info["lora_a"] == 0 or info["lora_a"] != info["lora_b"]:
            problems.append(f"expected matching LoRA A and B tensors, found {info['lora_a']} A and {info['lora_b']} B")
    except (OSError, ValueError, KeyError, TypeError, struct.error) as exc:
        problems.append(f"adapter_model.safetensors unreadable ({type(exc).__name__}: {exc})")
    report = adapter.parent / "lora_modules.json"
    if report.is_file() and "tensors" in info:
        try:
            count = int(json.loads(report.read_text(encoding="utf-8"))["count"])
            info["expected_modules"] = count
            if info["tensors"] != 2 * count:
                problems.append(f"{info['tensors']} tensors for the {count} LoRA modules the trainer attached (expected {2 * count})")
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return problems, info


def verify(adapter: Path, saved: Path, environ=os.environ, *, allow_legacy: bool = False) -> tuple[int, str]:
    now = identity(adapter)
    if not Path(saved).is_file():
        if environ.get(OVERRIDE) == "1":
            return 0, f"WARNING: no {NAME} for the saved trials; {OVERRIDE}=1, resuming UNVERIFIED with adapter {now['sha256'][:12]}"
        return 3, (f"no {NAME} beside the saved eval trials (an older run): cannot prove they came from this adapter. "
                   f"Set {OVERRIDE}=1 to resume anyway")
    old = json.loads(Path(saved).read_text())
    if old.get("sha256") != now["sha256"]:
        return 1, (f"saved eval trials came from adapter {str(old.get('sha256'))[:12]} (round {old.get('round')}), the selected "
                   f"adapter is {now['sha256'][:12]} (round {now['round']}): refusing to mix adapters in one eval")
    if now["config_sha256"] is None:
        return 1, (f"the selected adapter's adapter_config.json is missing or unreadable: its config cannot be matched to the saved "
                   f"trials, refusing to resume")
    if "config_sha256" not in old:
        if allow_legacy or environ.get(LEGACY_OVERRIDE) == "1":
            return 0, (f"WARNING: {Path(saved).name} is a legacy identity (weights only, no config_sha256); the weights match "
                       f"({now['sha256'][:12]}) but the adapter config is UNVERIFIED ({LEGACY_OVERRIDE}=1 / {LEGACY_FLAG})")
        return 4, (f"{Path(saved).name} is a legacy identity with no config_sha256: the weights match ({now['sha256'][:12]}) but "
                   f"nothing proves the saved trials used the same adapter_config.json (e.g. lora_alpha). Start a fresh eval, or set "
                   f"{LEGACY_OVERRIDE}=1 (or pass {LEGACY_FLAG}) to resume with the config unverified")
    if old.get("config_sha256") != now["config_sha256"]:
        return 1, (f"saved eval trials came from adapter config {str(old.get('config_sha256'))[:12]}, the selected adapter's "
                   f"adapter_config.json is {now['config_sha256'][:12]} (same weights {now['sha256'][:12]}, different config, "
                   f"e.g. lora_alpha or rank): refusing to mix two policies in one eval")
    return 0, f"adapter matches the saved trials ({now['sha256'][:12]}, config {now['config_sha256'][:12]}, round {now['round']})"


def main(argv=None) -> int:
    a = list(sys.argv[1:] if argv is None else argv)
    allow_legacy = LEGACY_FLAG in a
    a = [x for x in a if x != LEGACY_FLAG]
    if allow_legacy and a[:1] != ["verify"]:
        print(f"{LEGACY_FLAG} applies to verify only", file=sys.stderr)
        return 2
    if len(a) != 3 or a[0] not in ("write", "write-complete", "verify"):
        print(__doc__, file=sys.stderr)
        return 2
    if a[0] in ("write", "write-complete"):
        ident = identity(Path(a[1]))
        if a[0] == "write-complete":
            if "partial" in ident:
                print(f"[pod] adapter {a[1]} is a PARTIAL adapter ({PARTIAL_MARKER}: training did not finish); refusing to write "
                      f"a complete identity for it", file=sys.stderr)
                return 1
            problems, info = completeness(Path(a[1]))
            if problems:
                for msg in problems:
                    print(f"[pod] adapter {a[1]} is incomplete: {msg}", file=sys.stderr)
                return 1
            ident["complete"] = info
            print(f"[pod] adapter complete: {info['tensors']} tensors, {info['bytes']} bytes, sha256 {ident['sha256'][:12]}")
        p = Path(a[2])
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(ident, indent=2), encoding="utf-8")
        os.replace(tmp, p)
        return 0
    rc, msg = verify(Path(a[1]), Path(a[2]), allow_legacy=allow_legacy)
    print(f"[pod] {msg}", file=sys.stderr if rc else sys.stdout)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
