# Deployment web never becomes ready

The Deployment `web` in namespace `$NS` never becomes ready. It is meant to run busybox 1.36. Find out why and fix it so that `web` has 2 available replicas.

Change the Deployment in place; don't delete it. The manifests it was created from are in `/work/manifests`. `kubectl` is configured for the cluster, and `kmon -n $NS` gives a quick health summary.
