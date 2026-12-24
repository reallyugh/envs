# Repair the application's mounted configuration

The `mount-demo` Deployment in namespace `$NS` cannot start because its configuration volumes do not mount. Repair the live Deployment so its `app` container becomes ready with the `app-settings` ConfigMap mounted at `/etc/mount-demo/config/app.conf` and the `app-credentials` Secret mounted at `/etc/mount-demo/credentials/token`.

The mounted files must contain the existing ConfigMap and Secret values. Preserve those objects and their data, the Deployment name, container name, and mount paths. The Secret contains synthetic test data; avoid printing its contents. The original manifest is in `/work/manifests`.
