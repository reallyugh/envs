# Not used by Docker-free runs (the harness copies environment/app/ and runs environment/setup.sh on the
# host). It exists because the Harbor layout and pi_coevolve.validation require it. The Docker backend
# needs the offline index reachable at localhost:8081 from the container (docker run --network host
# with the index running on the host), which the Docker-free runs do not need.
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

RUN pip install --no-cache-dir uv
RUN command -v git >/dev/null 2>&1 || (apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*)

WORKDIR /app
COPY app/ /app/
COPY setup.sh /opt/setup.sh
RUN APP_DIR=/app CVE_SKIP_INDEX=1 bash /opt/setup.sh \
    && git init -q \
    && git config user.email "env@harbor.local" \
    && git config user.name "Harbor Env" \
    && git add -A \
    && git commit -q -m "Initial vulnerable project"
