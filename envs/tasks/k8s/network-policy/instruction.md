# Restore restricted access to the backend

In namespace `$NS`, the `trusted-client` pod times out when it tries to reach the `backend` pod on TCP port 8080. Repair the `backend-ingress` NetworkPolicy so same-namespace clients labeled `access=trusted` receive `backend ok` over HTTP. The `untrusted-client` pod must remain blocked from the backend.

Keep the fixture pods and their labels intact. The `connectivity-control` pod and its policy provide fixed connectivity checks. Manifests are in `/work/manifests`.
