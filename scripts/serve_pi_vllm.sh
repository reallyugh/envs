#!/usr/bin/env bash
# Serve Qwen/Qwen3.8-27B + trained Pi LoRA adapter with vLLM using the exact flags from
# `harness-hub/Qwen3.8-27B-pi-adapted`, and write ~/.pi/agent/models.json.
#
# Usage:
#   ./scripts/serve_pi_vllm.sh [ADAPTER_PATH_OR_HF_REPO] [PORT]
#   Example: ./scripts/serve_pi_vllm.sh runs/colab_coevolve/round_03/adapter 8000
#   Example: ./scripts/serve_pi_vllm.sh harness-hub/Qwen3.8-27B-pi-adapted 8000

set -euo pipefail

ADAPTER="${1:-harness-hub/Qwen3.8-27B-pi-adapted}"
PORT="${2:-8000}"
BASE_MODEL="${BASE_MODEL:-Qwen/Qwen3.8-27B}"

mkdir -p "${HOME}/.pi/agent"
cat <<EOF > "${HOME}/.pi/agent/models.json"
{
  "providers": {
    "local": {
      "baseUrl": "http://localhost:${PORT}/v1",
      "api": "openai-completions",
      "apiKey": "dummy",
      "models": [{ "id": "qwen3.8-pi" }]
    }
  }
}
EOF

echo "Wrote ${HOME}/.pi/agent/models.json (api=openai-completions, model=qwen3.8-pi)"
echo "Run Pi in another terminal:"
echo "  pi --provider local --model qwen3.8-pi --print \"Find and fix the failing tests.\""
echo ""

exec vllm serve "${BASE_MODEL}" \
  --host 0.0.0.0 \
  --port "${PORT}" \
  --enable-lora \
  --max-lora-rank 32 \
  --lora-modules "qwen3.8-pi=${ADAPTER}" \
  --language-model-only \
  --enable-prefix-caching \
  --mamba-cache-mode align \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_xml \
  --reasoning-parser qwen3 \
  --default-chat-template-kwargs '{"enable_thinking": false}' \
  --max-model-len 131072
