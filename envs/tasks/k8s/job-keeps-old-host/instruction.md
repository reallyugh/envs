# The copy job still talks to the old database

In namespace `$NS` the Job `ledger-copy` was started to copy data into the new database `ledger-new.data.svc`, but it was given the old host `ledger-old.data.svc`. Changing the file and applying it ends with an error.

Get the Job `ledger-copy` to run against `ledger-new.data.svc`. The Deployment `ledger` must stay on `ledger-old.data.svc` until the move is finished next week, also when its pods restart.

House rule: database settings come from ConfigMaps and are never written into a workload. Keep the images, commands and the names of the variables. Manifests are in `/work/manifests`; `kmon -n $NS` gives a health summary. Only the cluster is checked, not the files in `/work/manifests`.
