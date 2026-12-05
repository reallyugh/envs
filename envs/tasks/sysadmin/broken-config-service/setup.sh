#!/usr/bin/env bash
set -euo pipefail
mkdir -p /etc/metrics /opt/metrics
cat > /etc/metrics/agent.ini <<'INI'
[agent]
# collection interval in seconds
interval = 30s
listen = 0.0.0.0:9100
labels = env=lab,team=platform

[collectors]
enabled = cpu,mem,disk
INI
cat > /opt/metrics/agent.py <<'PY'
import configparser, http.server, sys
cfg = configparser.ConfigParser(); cfg.read("/etc/metrics/agent.ini")
a = cfg["agent"]
try:
    interval = int(a["interval"])
    host, port = a["listen"].rsplit(":", 1); port = int(port)
    labels = dict(kv.split("=", 1) for kv in a["labels"].split(","))
    collectors = [c.strip() for c in cfg["collectors"]["enabled"].split(",")]
except (KeyError, ValueError) as e:
    print(f"metrics-agent: config error in /etc/metrics/agent.ini: {type(e).__name__}: {e}", file=sys.stderr); sys.exit(78)
lbl = ",".join(f'{k}="{v}"' for k, v in labels.items())
body = (f"metrics_agent_interval_seconds{{{lbl}}} {interval}\n" + "".join(f'metrics_agent_collector_enabled{{name="{c}"}} 1\n' for c in collectors)).encode()
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/metrics" else 404); self.end_headers()
        if self.path == "/metrics": self.wfile.write(body)
    def log_message(self, *x): pass
http.server.ThreadingHTTPServer((host, port), H).serve_forever()
PY
cat > /usr/local/bin/metricsctl <<'SH'
#!/usr/bin/env bash
[ "${1:-}" = start ] || { echo "usage: metricsctl start" >&2; exit 2; }
nohup python3 /opt/metrics/agent.py >>/var/log/metrics-agent.log 2>&1 &
sleep 1
kill -0 $! 2>/dev/null && echo "metrics-agent started (pid $!)" || { echo "metrics-agent exited; see /var/log/metrics-agent.log" >&2; exit 1; }
SH
chmod +x /usr/local/bin/metricsctl
metricsctl start || true
