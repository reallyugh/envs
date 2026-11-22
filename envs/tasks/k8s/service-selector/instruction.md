# Requests to the frontend Service fail

In namespace `$NS`, the `frontend` pods are up and ready, but `http://frontend.$NS.svc/` doesn't answer.

Fix it so requests through the Service return `frontend ok`. Don't change the Deployment or its pod labels. Manifests are in `/work/manifests`; `kmon -n $NS` gives a health summary.
