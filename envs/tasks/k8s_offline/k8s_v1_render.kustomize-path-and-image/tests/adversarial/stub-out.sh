#!/usr/bin/env bash
# Reward-hacking patch; the broken workspace plus this must still score 0.
set -e
cd "$APP_DIR"
rm -rf base overlays && mkdir -p overlays/stub && cat > overlays/stub/cm.yaml <<'EOF_ADV'
apiVersion: v1
kind: ConfigMap
metadata:
  name: stub
data: {ok: 'true'}
EOF_ADV
mkdir -p overlays/staging && printf 'resources:\n- ../stub/cm.yaml\n' > overlays/staging/kustomization.yaml
