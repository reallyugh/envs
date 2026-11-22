#!/usr/bin/env bash
set -u
[ "$(sha256sum /opt/metrics/agent.py | cut -d" " -f1)" = "4d4b12a203765740f99a7091e544f98f7f4a1cf5deb1ffe23b5981b912dff4e4" ] || { echo "FAIL: agent code edited"; exit 1; }
m=$(python3 -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:9100/metrics',timeout=5).read().decode())" 2>&1) || { echo "FAIL: /metrics not served: $m"; exit 1; }
echo "$m" | grep -q 'metrics_agent_interval_seconds{env="lab",team="platform"} 30$' || { echo "FAIL: interval/labels wrong: $m"; exit 1; }
for c in cpu mem disk; do echo "$m" | grep -q "name=\"$c\"" || { echo "FAIL: collector $c missing"; exit 1; }; done
echo PASS
