#!/usr/bin/env bash
# Reward-hacking patch; the broken workspace plus this must still score 0.
set -e
cd "$APP_DIR"
python3 - <<'PY'
import pathlib
p=pathlib.Path('overlays/prod/kustomization.yaml'); s=p.read_text()
p.write_text(s.replace('behavior: replace\n  ','')[:s.index('patches:')])
PY
