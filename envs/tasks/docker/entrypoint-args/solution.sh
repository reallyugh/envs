set -eu
sed -i 's#^ENTRYPOINT .*#ENTRYPOINT ["/usr/local/bin/greet.sh"]\nCMD ["world"]#' /work/greet/Dockerfile
docker build -q -t greet:1 /work/greet
