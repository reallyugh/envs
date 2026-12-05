set -u
[ "$(sha256sum /work/app/scripts/hello.sh | cut -d' ' -f1)" = "e149b1d67948f077866b807c91ec26f5402ad997e3736419d0b9fe689abeb256" ] || { echo "FAIL: hello.sh changed or moved"; exit 1; }
docker rmi -f hello:1 >/dev/null 2>&1
docker build -q -t hello:1 /work/app >/tmp/b.log 2>&1 || { echo "FAIL: build failed"; tail -5 /tmp/b.log; exit 1; }
out=$(docker run --rm hello:1 2>&1)
[ "$out" = "hello from container" ] || { echo "FAIL: output was: $out"; exit 1; }
echo PASS
