#!/usr/bin/env bash
set -u
rm -f /var/backups/report.txt
out=$(backup-report 2>&1) || { echo "FAIL: backup-report exited non-zero: $out"; exit 1; }
grep -qx 'backup ok: 3 archives' /var/backups/report.txt || { echo "FAIL: report content: $(cat /var/backups/report.txt 2>&1)"; exit 1; }
got=$(tr -d '\r' < /usr/local/bin/backup-report | sha256sum | cut -d' ' -f1)
[ "$got" = "8045defaf4d16cb1329fef5a070d29df3da78a2f13807c333a5ad1a71164aa83" ] || { echo "FAIL: script logic was changed"; exit 1; }
echo PASS
