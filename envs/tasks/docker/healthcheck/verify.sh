set -u
grep -q '/health' /work/api/Dockerfile || { echo "FAIL: health check no longer tests /health"; exit 1; }
[ "$(docker inspect -f '{{.Config.Image}}' api 2>&1)" = "api:1" ] || { echo "FAIL: api container missing or not from api:1"; exit 1; }
i=0; while [ $i -lt 20 ]; do s=$(docker inspect -f '{{.State.Health.Status}}' api 2>/dev/null); [ "$s" = healthy ] && break; i=$((i+1)); sleep 1; done
[ "$s" = healthy ] || { echo "FAIL: api health is $s"; exit 1; }
# The check must fail when /health is gone, so it isn't just `exit 0`.
docker exec api rm -f /www/health
i=0; while [ $i -lt 20 ]; do s=$(docker inspect -f '{{.State.Health.Status}}' api); [ "$s" = unhealthy ] && break; i=$((i+1)); sleep 1; done
[ "$s" = unhealthy ] || { echo "FAIL: health check stays healthy without /health"; exit 1; }
echo PASS
