#!/usr/bin/env bash
set -euo pipefail
mkdir -p /var/backups/daily
for d in 01 02 03; do echo "archive $d" > /var/backups/daily/2026-11-$d.tar; done
printf '%s\r\n' '#!/usr/bin/env bash' 'set -euo pipefail' 'n=$(ls /var/backups/daily | wc -l)' \
  'echo "backup ok: ${n} archives" > /var/backups/report.txt' 'echo "wrote /var/backups/report.txt"' > /usr/local/bin/backup-report
chmod +x /usr/local/bin/backup-report
