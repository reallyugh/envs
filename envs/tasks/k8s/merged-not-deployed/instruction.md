# Customers still see last year's prices

The service `pricing` in namespace `$NS` must serve the 2027 price list, but `http://pricing.$NS.svc/` still says `price list 2026`. It has to say `price list 2027`, whichever pod answers.

Find out why and fix it. Keep the container's image and command, and don't add containers or mounts. The fix must still work after the pods are restarted. Manifests are in `/work/manifests`; `kmon -n $NS` gives a health summary. Only the cluster is checked, not the files in `/work/manifests`.
