set -eu
mkdir -p /work && cp -a /task/site /work/site && rm -rf /task
docker run -d --name web --restart unless-stopped -p 8081:8080 -v /work/site:/www:ro busybox:1.36 httpd -f -v -p 127.0.0.1:8080 -h /www >/dev/null
