set -u
i=0; until body=$(wget -qO- -T 3 http://127.0.0.1:8081/ 2>/dev/null); do i=$((i+1)); [ $i -ge 10 ] && break; sleep 1; done
echo "$body" | grep -q 'status page' || { echo "FAIL: port 8081 did not serve the status page"; exit 1; }
[ "$(docker inspect -f '{{.State.Running}} {{.HostConfig.RestartPolicy.Name}} {{.Config.Image}}' web 2>&1)" = "true unless-stopped busybox:1.36" ] || { echo "FAIL: web container: $(docker inspect -f '{{.State.Running}} {{.HostConfig.RestartPolicy.Name}} {{.Config.Image}}' web 2>&1)"; exit 1; }
docker inspect -f '{{range .Mounts}}{{.Source}} {{end}}' web | grep -q '/work/site' || { echo "FAIL: not serving /work/site"; exit 1; }
echo PASS
