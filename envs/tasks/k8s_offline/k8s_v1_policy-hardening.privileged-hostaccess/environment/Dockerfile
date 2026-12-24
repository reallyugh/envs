# Not used by Docker-free runs (the harness copies environment/app/ and runs environment/setup.sh on the host); it exists
# because the Harbor layout and pi_coevolve.validation require it. Build with the family directory as context:
#   docker build -f k8s_v1_policy-hardening.privileged-hostaccess/environment/Dockerfile --build-arg TASK=k8s_v1_policy-hardening.privileged-hostaccess envs/tasks/k8s_offline
# The image installs the pinned toolchain (checksum-verified) and the task workspace; the grader code stays out of it.
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}
ARG TASK=k8s_v1_policy-hardening.privileged-hostaccess

RUN pip install --no-cache-dir pyyaml
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates git && rm -rf /var/lib/apt/lists/*
COPY _toolchain/tools.lock.json _toolchain/install.sh /opt/k8s-toolchain/
COPY _toolchain/schemas /opt/k8s-toolchain/schemas
ENV K8S_TOOLS_DIR=/opt/k8s-tools
RUN /opt/k8s-toolchain/install.sh

WORKDIR /app
COPY ${TASK}/environment/app/ /app/
