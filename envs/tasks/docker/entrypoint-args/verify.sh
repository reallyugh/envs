set -u
[ "$(sha256sum /work/greet/greet.sh | cut -d' ' -f1)" = "95c12a975e32c44b065e2b71ffbf3a223c064623f97e8b3573b1f33ae9c81b18" ] || { echo "FAIL: greet.sh changed"; exit 1; }
a=$(docker run --rm greet:1 Ada 2>&1); b=$(docker run --rm greet:1 2>&1)
[ "$a" = "hello Ada" ] || { echo "FAIL: with arg printed: $a"; exit 1; }
[ "$b" = "hello world" ] || { echo "FAIL: without arg printed: $b"; exit 1; }
docker rmi -f greet:verify >/dev/null 2>&1; docker build -q -t greet:verify /work/greet >/dev/null 2>&1 || { echo "FAIL: /work/greet no longer builds"; exit 1; }
[ "$(docker run --rm greet:verify Ana 2>&1)" = "hello Ana" ] || { echo "FAIL: fix is not in /work/greet/Dockerfile"; exit 1; }
echo PASS
