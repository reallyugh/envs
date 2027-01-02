# The fix for web never lasts

In namespace `$NS` the Deployment `web` must use the catalog at `http://catalog-v2` (variable `CATALOG_URL`). People have set this on the Deployment more than once, and each time it was back to `http://catalog` a few minutes later.

Make the change last. `web-stage` must stay on `http://catalog` for now, and nothing else about the two apps may change.

Both Deployments are written by a sync, which reads everything from ConfigMaps in this namespace. `/work/manifests/sync.sh` is what it does. It must stay switched on. It is not running while you work; its next run comes right after you are done. You may run `sync.sh` by hand. Only the cluster is checked, not the files in `/work/manifests`.
