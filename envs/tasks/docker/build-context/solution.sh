set -eu
sed -i 's#^COPY src/hello.sh#COPY scripts/hello.sh#' /work/app/Dockerfile
sed -i '/^scripts\/$/d' /work/app/.dockerignore
docker build -q -t hello:1 /work/app
