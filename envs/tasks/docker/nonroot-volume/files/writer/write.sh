#!/bin/sh
set -e
date -u +%FT%TZ > /data/last-run.txt
echo "wrote /data/last-run.txt as uid $(id -u)"
