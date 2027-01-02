# The report Job never completes

The Job `report` in namespace `$NS` wrote its whole report within seconds, but it is still not Complete, and the step that waits for it is stuck. Find out why and fix it so that `report` completes by itself, now and every time it is run.

Keep `log-shipper`: it must run next to the report while it is being written, and its own log must still get every line. Any kind of container will do for `log-shipper`, as long as it does that. Keep the image and the report's output. You may delete the Job and make it again under the same name. Manifests are in `/work/manifests`; `kmon -n $NS` gives a health summary. Only the cluster is checked, not the files in `/work/manifests`.
