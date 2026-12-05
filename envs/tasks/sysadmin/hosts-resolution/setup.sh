#!/usr/bin/env bash
set -euo pipefail
mkdir -p /etc/app
printf 'DB_HOST=db.internal\nDB_ADDR=10.20.0.15\nDB_PORT=5432\n' > /etc/app/db.env
cat >> /etc/hosts <<'H'
# --- app hosts (managed by hand, see ticket OPS-112) ---
10.20.0.7   cache.internal
10.20.0.51  db.internal db
10.20.0.15  db.intrenal
H
cat > /usr/local/bin/dbcheck <<'SH'
#!/usr/bin/env bash
. /etc/app/db.env
got=$(getent ahostsv4 "$DB_HOST" | awk 'NR==1{print $1}')
if [ "$got" = "$DB_ADDR" ]; then echo "ok: $DB_HOST -> $got"; else echo "FAIL: $DB_HOST resolves to '${got:-nothing}', expected $DB_ADDR" >&2; exit 1; fi
SH
chmod +x /usr/local/bin/dbcheck
