#!/usr/bin/env bash
set -euo pipefail
mkdir -p /srv/app /etc/app /tmp/.cache/legacy
printf 'PORT=8080\n' > /etc/app/app.conf
cat > /srv/app/app.py <<'PY'
import http.server, os
port = int(dict(l.strip().split("=", 1) for l in open("/etc/app/app.conf") if "=" in l)["PORT"])
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"app ok\n" if self.path == "/health" else b"hello\n"
        self.send_response(200); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
PY
cat > /usr/local/bin/appctl <<'SH'
#!/usr/bin/env bash
case "${1:-}" in
  start)
    nohup python3 /srv/app/app.py >>/var/log/app.log 2>&1 &
    sleep 1
    if kill -0 $! 2>/dev/null; then echo "app started (pid $!)"; else echo "app failed to start, see /var/log/app.log" >&2; exit 1; fi ;;
  *) echo "usage: appctl start" >&2; exit 2 ;;
esac
SH
chmod +x /usr/local/bin/appctl
echo 'legacy cache' > /tmp/.cache/legacy/index.html
# The stray process: an old cache server someone left running, under a misleading name.
(cd /tmp/.cache/legacy && exec -a "[kcached]" nohup python3 -m http.server 8080 >/dev/null 2>&1 &)
sleep 1
appctl start || true
