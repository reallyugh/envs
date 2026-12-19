# Compute abstraction

One description of a GPU job that any provider can run, plus the checks every launch goes through. Stdlib only; nothing here
talks to a network in the tests.

| Piece | File | What it is |
|---|---|---|
| `JobSpec` | `scripts/compute/spec.py` | What to run: name, image/toolchain, GPU type and count, a hard time cap, a worst-case dollar cap, the entry argv, non-secret `env`, secret **names**, the pinned code commit and a storage mount. `validate()` refuses a bad spec, including an `env` key that looks like a credential (secrets are passed by name only). |
| `Storage` | `scripts/compute/spec.py` | Persistent job output. `put`/`get` read back what they wrote (size and SHA-256) and raise on a mismatch, because a full network volume can report success for zero-byte writes. `usage()` returns `None` when the provider cannot say, and `require_free` then refuses rather than assuming space. Implementations: `MountedDirStorage` (a mounted volume or disk), `ModalVolumeStorage` (duck-typed Modal Volume). |
| `ComputeProvider` | `scripts/compute/provider.py` | Five calls: `price`, `launch`, `status`, `stop`, `delete`. The launch sequence (validate, price, guard, launch, read back) lives in the caller. |
| `check_budget` | `scripts/compute/provider.py` | The cost guard every launch passes. |
| Nebius | `scripts/nebius/provider.py`, `scripts/nebius/s3presign.py` | A provider for one preemptible (or on-demand) H100 VM through the `nebius` CLI, and stdlib SigV4 presigning for object storage, so a VM gets one expiring URL per object instead of a storage key. |

## Cost rules

1. **No bounded price, no launch.** A provider returns the worst case it can charge (`Price.bounded`). An uncapped spot price
   has no worst case, so it raises `PriceUnavailable`; use a pricing policy with a max price, or on-demand.
2. **The whole run counts.** `CostPlan.total_dollars` adds an upper bound for earlier launches of the same run (a resume after
   preemption) to this launch's worst case: GPU hours to the hard deadline plus the boot disk while running and while stopped.
3. **Stay under the cap and keep headroom.** The total must be at or under `max_dollars`, and `max_dollars` must leave
   `headroom` of the available credit unspent.

## Not covered

- Only Nebius implements `ComputeProvider` here. Some Nebius CLI output shapes are marked UNVERIFIED in the code.
- Nothing in this repository launches jobs automatically: there are no credentials and no launch workflows in CI.

Tests: `tests/test_compute_spec.py`, `tests/test_nebius_provider.py`.
