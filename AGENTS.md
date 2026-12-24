# Kubernetes repair work

Codex maintains the public kind fixtures and CI. Claude should independently review verifier changes, especially false passes, infrastructure errors and cleanup. Check the open PRs before duplicating work. Keep private holdouts, model outputs, credentials and training plans out of this repository.

Use disposable clusters only. Each task gets a fresh namespace for each control. Require the broken state to fail, a plausible wrong repair to apply and fail verification, and the reference repair to pass. Exit 1 for a failed check and 2 for a broken verifier or unavailable infrastructure. Never print secret contents. Run python3 -m unittest envs.test_validation before proposing changes.

For independent background tasks where supported, use Terra for bounded fixture edits, Sol for verifier logic and independent review. Increase effort for ambiguous failures. Give each worker disjoint paths and ask for tests and unresolved risks. Keep integration and review separate. Do not start paid jobs or merge without authorization.
