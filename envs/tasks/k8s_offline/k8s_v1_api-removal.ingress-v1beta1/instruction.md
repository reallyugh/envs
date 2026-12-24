# Kubernetes manifests, offline checks only

You are working in `/app`, a manifest repository. There is no cluster and no network: everything is checked offline with
pinned tools against the Kubernetes 1.34.0 schemas. Use the bash tool for everything and do not read or write outside `/app`.

- `./check.sh` renders the manifests and runs the same schema check (`kubeconform -strict`) and policy check (`conftest`) the
  grader starts from. The tools are `kubeconform`, `conftest` and `kustomize` in `$K8S_TOOLS_DIR/bin`. The grader has more checks
  than `check.sh` (it keeps a list of the objects that must still exist, and checks that their intent is unchanged).
- `policy/` is a read-only reference copy of the Rego policies. The grader uses its own copy, and changing, disabling or
  deleting anything in `policy/` fails the task. Policy exemptions, skip or ignore annotations and labels are not accepted either.
- Fix the problem at its source. Deleting or replacing the broken objects with stubs does not count: the same objects must still
  exist with the same intent.

## The task

The `shop` namespace's manifests were written for Kubernetes 1.13. The cluster is now 1.34 and `kubectl apply` rejects the Ingress: `extensions/v1beta1` was removed in 1.22. Port it to the current API without changing what it routes: host `shop.example.com`, path `/` to Service `web` port 80, TLS with secret `shop-tls`, ingress class `nginx` (use `spec.ingressClassName`, not the old annotation). Do not touch the Deployment or the Service.

When you are done, reply with a one-line summary and no tool call.
