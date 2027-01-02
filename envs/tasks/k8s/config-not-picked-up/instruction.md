# Uploads over 10 MB are refused

The service `uploads` in namespace `$NS` takes files of up to 10 MB. It must take 50 MB: `http://uploads.$NS.svc/` says `max upload 10M` and has to say `max upload 50M`, whichever pod answers.

The limit must keep coming from the ConfigMap `upload-settings`; don't write it into the Deployment. Any key of `upload-settings` will do. Keep the container's image and command, and don't add containers or mounts. The fix must still work after the pods are restarted. Manifests are in `/work/manifests`; `kmon -n $NS` gives a health summary. Only the cluster is checked, not the files in `/work/manifests`.
