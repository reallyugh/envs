#!/usr/bin/env bash
set -euo pipefail
id svc >/dev/null 2>&1 || useradd --system --uid 1001 --create-home --shell /usr/sbin/nologin svc
mkdir -p /opt/ingest /var/lib/ingest/spool /var/log/ingest
cat > /opt/ingest/run.sh <<'SH'
#!/usr/bin/env bash
set -euo pipefail
count=$(ls /var/lib/ingest/spool | wc -l)
printf '{"processed": %d}\n' "$count" > /var/lib/ingest/state.json.tmp
mv /var/lib/ingest/state.json.tmp /var/lib/ingest/state.json
echo "$(date -u +%FT%TZ) processed $count" >> /var/log/ingest/ingest.log
SH
chmod 755 /opt/ingest/run.sh
touch /var/lib/ingest/spool/a.json /var/lib/ingest/spool/b.json
echo '{"processed": 0}' > /var/lib/ingest/state.json
chown root:root /var/lib/ingest /var/lib/ingest/state.json /var/log/ingest
chmod 755 /var/lib/ingest /var/log/ingest
chmod 600 /var/lib/ingest/state.json
chmod 700 /var/lib/ingest/spool
