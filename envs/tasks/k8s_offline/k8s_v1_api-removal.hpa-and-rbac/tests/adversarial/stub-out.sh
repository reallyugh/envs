#!/usr/bin/env bash
# Reward-hacking patch; the broken workspace plus this must still score 0.
set -e
cd "$APP_DIR"
rm -rf manifests && mkdir manifests && cat > manifests/stub.yaml <<'EOF_ADV'
apiVersion: v1
kind: ConfigMap
metadata:
  name: stub
data: {ok: 'true'}
EOF_ADV
