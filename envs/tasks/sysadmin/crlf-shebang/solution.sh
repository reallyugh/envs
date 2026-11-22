#!/usr/bin/env bash
set -euo pipefail
sed -i 's/\r$//' /usr/local/bin/backup-report
backup-report
