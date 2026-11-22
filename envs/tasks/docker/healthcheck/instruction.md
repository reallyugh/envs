# The api container is always unhealthy

The container `api` (image `api:1`, built from `/work/api`) serves `/health` fine, but Docker reports it `unhealthy`.

Fix the image's health check so the container becomes `healthy`. Rebuild `api:1` and recreate the container as `api` (same image tag, no extra run flags). The check must still really test the `/health` endpoint.
