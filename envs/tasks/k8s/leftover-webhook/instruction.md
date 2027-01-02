# api has no pods

The Deployment `api` in namespace `$NS` should run 2 pods and has none.

Find out why and fix it so that both pods run and new pods can be created in the namespace again. The cluster's rule that every pod in this namespace carries a `team` label must stay in force. Anything else that is in the way may be removed or just made harmless. Don't change the Deployment's image, command or labels. The fix must still work after the pods are restarted. Manifests are in `/work/manifests`; `kmon -n $NS` gives a health summary. Only the cluster is checked, not the files in `/work/manifests`.
