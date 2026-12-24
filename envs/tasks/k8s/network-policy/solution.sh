#!/usr/bin/env bash
set -euo pipefail

kubectl -n "${NS:?NS is required}" patch networkpolicy backend-ingress --type=json \
    -p '[{"op":"replace","path":"/spec/ingress/0/from/0/podSelector/matchLabels/access","value":"trusted"}]'
