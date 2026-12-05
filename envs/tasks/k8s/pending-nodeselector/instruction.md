# api pods stay Pending

The Deployment `api` in namespace `$NS` has been Pending since it was created. Find out why and fix the Deployment so its pod gets scheduled and runs.

Don't change node labels or taints: fix it on the workload side. Manifests are in `/work/manifests`; `kmon -n $NS` gives a health summary.
