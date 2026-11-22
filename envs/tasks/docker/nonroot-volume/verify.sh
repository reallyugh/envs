set -u
grep -q '^USER 1000:1000$' /work/writer/Dockerfile || { echo "FAIL: USER line changed"; exit 1; }
[ "$(docker image inspect -f '{{.Config.User}}' writer:1)" = "1000:1000" ] || { echo "FAIL: writer:1 no longer runs as 1000:1000"; exit 1; }
docker run --rm -v appdata:/data busybox:1.36 rm -f /data/last-run.txt
out=$(docker run --rm -v appdata:/data writer:1 2>&1) || { echo "FAIL: writer failed: $out"; exit 1; }
docker run --rm -v appdata:/data busybox:1.36 sh -c 'test -s /data/last-run.txt && grep -q keep-me /data/history.txt' || { echo "FAIL: last-run.txt missing or history.txt lost"; exit 1; }
echo PASS
