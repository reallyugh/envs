#!/usr/bin/env bash
set -euo pipefail
chown -R svc:svc /var/lib/ingest /var/log/ingest
chmod 750 /var/lib/ingest/spool
runuser -u svc -- /opt/ingest/run.sh
