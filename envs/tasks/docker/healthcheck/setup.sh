set -eu
mkdir -p /work && cp -a /task/api /work/api && rm -rf /task
docker build -q -t api:1 /work/api >/dev/null
docker run -d --name api api:1 >/dev/null
