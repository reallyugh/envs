#!/usr/bin/env python3
"""Free preflight for the Inkling 2 Mini run on Tinker. Run it with your own TINKER_API_KEY.

Steps, all free or token-free:
  1. Ask Tinker which models it serves (`RestClient.get_server_capabilities`, no session) and
     print every Inkling entry with its trainable / sampleable flags and context length.
  2. Check that the config's `backend.base_model` is one of them and is trainable. If it is not,
     print the closest Inkling Mini ID so you can paste it into the config.
  3. Render a tiny Pi-style tool conversation with tml-renderers' Inkling2 renderer, offline, to
     confirm the renderer installs and accepts OpenAI-shaped messages and tools.
  4. With --check-lora only: create a rank-8 LoRA training client on that model and close the
     session straight away. No tokens are sampled or trained, so Tinker's per-token billing should
     not charge anything; check your Tinker usage page afterwards to be sure.

Exit code 0 when every step that ran passed.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from pi_coevolve.config import load_recipe_config


def _inkling_entries(models: list[Any]) -> list[Any]:
    return [m for m in models if "inkling" in str(getattr(m, "model_name", "") or "").lower()]


def _guess_mini(entries: list[Any]) -> str | None:
    for m in entries:
        name = str(m.model_name).lower()
        if "mini" in name and ("2" in name):
            return str(m.model_name)
    return None


def check_capabilities(base_model: str) -> bool:
    import tinker  # type: ignore[import-not-found]

    caps = tinker.RestClient().get_server_capabilities().result()
    models = list(caps.supported_models or [])
    entries = _inkling_entries(models)
    print(f"[preflight] Tinker reports {len(models)} model(s); Inkling entries:")
    for m in entries:
        print(
            f"  - {m.model_name}: trainable={m.trainable} sampleable={m.sampleable} "
            f"max_context={m.max_context_length}"
        )
    match = next((m for m in models if str(m.model_name) == base_model), None)
    if match is None:
        guess = _guess_mini(entries)
        hint = f" Closest Inkling 2 Mini ID: {guess!r}." if guess else " No Inkling 2 Mini entry found."
        print(f"[preflight] FAIL: backend.base_model {base_model!r} is not served by Tinker.{hint}")
        return False
    if not match.trainable:
        print(f"[preflight] FAIL: {base_model!r} is served but not trainable on this account")
        return False
    print(f"[preflight] OK: {base_model!r} is trainable (max context {match.max_context_length})")
    return True


def check_renderer(effort: Any) -> bool:
    from pi_coevolve.shim import make_render_adapter

    adapter = make_render_adapter("inkling", effort)
    messages = [
        {"role": "system", "content": "You are a coding agent."},
        {"role": "user", "content": "List the files in /app."},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "bash", "arguments": '{"command": "ls /app"}'}}
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "README.md\nsrc"},
    ]
    tools = [
        {
            "type": "function",
            "function": {
                "name": "bash",
                "description": "Run a shell command",
                "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]},
            },
        }
    ]
    ids, _parser = adapter.render(messages, tools)
    print(f"[preflight] OK: Inkling2 renderer produced a {len(ids)}-token prompt with a tool call and result")
    return bool(ids)


def check_lora(base_model: str, rank: int = 8) -> bool:
    import tinker  # type: ignore[import-not-found]

    service = tinker.ServiceClient()
    try:
        service.create_lora_training_client(base_model=base_model, rank=rank).result()
        print(f"[preflight] OK: Tinker accepted a rank-{rank} LoRA training client on {base_model!r}")
        return True
    except Exception as exc:
        print(f"[preflight] FAIL: LoRA training client on {base_model!r} was refused: {exc}")
        return False
    finally:
        try:
            service.close("success", detail="preflight").result()
        except Exception as exc:  # pragma: no cover - best effort
            print(f"[preflight] warning: could not close the session cleanly: {exc}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", type=Path, default=Path("configs/hosted_tinker_inkling2_mini.yaml"))
    p.add_argument("--check-lora", action="store_true", help="Also create and close a LoRA training client")
    p.add_argument("--skip-renderer", action="store_true")
    args = p.parse_args()

    cfg = load_recipe_config(args.config)
    base_model = str(cfg.backend.get("base_model", ""))
    ok = True

    if not os.environ.get("TINKER_API_KEY"):
        print("[preflight] TINKER_API_KEY is not set; skipping the Tinker checks")
        ok = False
    else:
        ok = check_capabilities(base_model) and ok
        if args.check_lora and ok:
            ok = check_lora(base_model) and ok

    if not args.skip_renderer:
        try:
            ok = check_renderer(cfg.model.get("reasoning_effort")) and ok
        except Exception as exc:
            print(f"[preflight] FAIL: Inkling2 renderer check failed: {exc}")
            ok = False

    print("[preflight] PASS" if ok else "[preflight] NOT PASSED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
