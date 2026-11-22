set -eu
docker run --rm -v appdata:/data busybox:1.36 chown -R 1000:1000 /data
docker run --rm -v appdata:/data writer:1
