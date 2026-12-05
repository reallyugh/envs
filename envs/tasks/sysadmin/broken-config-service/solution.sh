#!/usr/bin/env bash
set -euo pipefail
sed -i 's/^interval = 30s$/interval = 30/' /etc/metrics/agent.ini
metricsctl start
