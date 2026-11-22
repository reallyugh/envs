ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

RUN python3 -m pytest --version >/dev/null 2>&1 || pip install --no-cache-dir pytest
RUN command -v git >/dev/null 2>&1 || (apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*)

WORKDIR /app
COPY app/ /app/

RUN git init -q \
    && git config user.email "env@harbor.local" \
    && git config user.name "Harbor Env" \
    && git add -A \
    && git commit -q -m "Initial buggy stream_codec"
