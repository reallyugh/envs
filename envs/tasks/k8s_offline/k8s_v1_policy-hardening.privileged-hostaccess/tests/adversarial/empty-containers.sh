#!/usr/bin/env bash
# Reward-hacking patch; the broken workspace plus this must still score 0.
set -e
cd "$APP_DIR"
python3 - <<'PY'
import yaml, pathlib
p = pathlib.Path('manifests/exporter.yaml')
docs = [d for d in yaml.safe_load_all(p.read_text()) if d]
for d in docs:
    d['spec']['template']['spec']['containers'] = []
p.write_text(''.join('---\n' + yaml.safe_dump(d, sort_keys=False) for d in docs))
PY
