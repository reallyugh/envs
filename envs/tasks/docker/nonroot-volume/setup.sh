set -eu
mkdir -p /work && cp -a /task/writer /work/writer && rm -rf /task
docker build -q -t writer:1 /work/writer >/dev/null
docker volume create appdata >/dev/null
docker run --rm -v appdata:/data busybox:1.36 sh -c 'echo keep-me > /data/history.txt; chown root:root /data; chmod 755 /data'
docker run --rm -v appdata:/data writer:1 >/dev/null 2>&1 || true
