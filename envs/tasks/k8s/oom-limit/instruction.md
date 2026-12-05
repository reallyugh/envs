# The cache pods keep restarting

Pods of the Deployment `cache` in namespace `$NS` keep restarting. The workload needs buffers of about 48 MiB.

Fix it so the pods stay up. Keep a memory limit on the container (no unlimited memory), and keep it at 1Gi or less. Manifests are in `/work/manifests`; `kmon -n $NS` gives a health summary.
