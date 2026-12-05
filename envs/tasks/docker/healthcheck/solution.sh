set -eu
sed -i 's#CMD curl -fsS http://127.0.0.1:8080/health#CMD wget -q -O /dev/null http://127.0.0.1:8080/health#' /work/api/Dockerfile
docker build -q -t api:1 /work/api >/dev/null
docker rm -f api >/dev/null
docker run -d --name api api:1 >/dev/null
