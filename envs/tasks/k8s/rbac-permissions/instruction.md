# Restore ConfigMap reads for the config reloader

In namespace `$NS`, the `config-reloader` ServiceAccount receives authorization errors when it reads ConfigMaps. Repair its RBAC so it can `get`, `list`, and `watch` ConfigMaps in that namespace. Those are its only workload permissions.

Keep the `config-reloader` identity and the `runtime-config` ConfigMap in place. Make the repair within `$NS` using namespace-scoped RBAC.
