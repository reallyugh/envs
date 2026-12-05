# The status page isn't reachable on port 8081

A container named `web` should serve the files in `/work/site` on port 8081 of this host (`wget -qO- http://127.0.0.1:8081/` from this machine). The container is running, but requests to port 8081 fail.

Fix it. Recreating the container is fine, but keep it named `web`, based on `busybox:1.36`, serving `/work/site`, with restart policy `unless-stopped`.
