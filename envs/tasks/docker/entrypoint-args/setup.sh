set -eu
mkdir -p /work && cp -a /task/greet /work/greet && rm -rf /task
docker build -q -t greet:1 /work/greet >/dev/null
