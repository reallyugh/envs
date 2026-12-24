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

`kustomize build overlays/prod` fails with errors from the overlay's inline JSON patch and its ConfigMap generator. Fix the overlay (the base is read-only for you) so that Deployment `reports` gets the production resources and securityContext, and ConfigMap `reports-config` exists with `LOG_LEVEL: info` and `REGION: eu-west-1` and a stable name (no hash suffix), in namespace `reports`.

When you are done, reply with a one-line summary and no tool call.
