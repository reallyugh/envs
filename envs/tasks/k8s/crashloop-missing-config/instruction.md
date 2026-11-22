# The worker keeps crashing

The Deployment `worker` in namespace `$NS` is crash-looping. It should start and stay up, connected to the queue URL that is already in its ConfigMap `worker-config`.

Fix it without changing the worker's command, and don't hard-code the URL in the Deployment: it must still come from the ConfigMap. Manifests are in `/work/manifests`; `kmon -n $NS` gives a health summary.
