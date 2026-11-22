set -eu
mkdir -p /work && cp -a /task/app /work/app && rm -rf /task
chmod +x /work/app/scripts/hello.sh
docker build -q -t hello:1 /work/app >/dev/null 2>&1 || true
