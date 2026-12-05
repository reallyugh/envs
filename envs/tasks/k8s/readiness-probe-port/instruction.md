# The web Service has no endpoints

In namespace `$NS`, the pods of Deployment `web` are running, but the Service `web` sends traffic nowhere and requests to `http://web.$NS.svc/` fail.

Fix it so the Service has ready endpoints and serves `web ok`. Keep a readiness probe on the container: it must still really check the web server. Manifests are in `/work/manifests`; `kmon -n $NS` gives a health summary.
