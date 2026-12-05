# The ingest job fails with permission denied

The ingest job runs as the unprivileged user `svc`:

    runuser -u svc -- /opt/ingest/run.sh

It fails. Fix the permissions so that command succeeds.

Constraints: the job must keep running as `svc` (not root), do not edit `/opt/ingest/run.sh`, and do not make any file or directory world-writable.
