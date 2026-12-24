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

Three workloads fail the policy: Deployment `worker` and CronJob `cleanup` have no `resources`, Deployment `worker` runs `ghcr.io/example/worker:latest` and Deployment `scheduler` has no tag at all. Add requests and limits (cpu and memory, both) to every container, and pin the images: `worker` to `1.9.1` and `scheduler` to `2.3.0` (same repositories). Everything else stays as it is.

When you are done, reply with a one-line summary and no tool call.
