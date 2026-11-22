set -eu
docker rm -f web >/dev/null
docker run -d --name web --restart unless-stopped -p 8081:8080 -v /work/site:/www:ro busybox:1.36 httpd -f -v -p 0.0.0.0:8080 -h /www >/dev/null
