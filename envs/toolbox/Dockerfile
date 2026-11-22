# Toolbox the agent's shell runs in for k8s tasks: kubectl + python + kmon. No cluster credentials are baked in;
# the runner mounts a kubeconfig read-only at /root/.kube/config.
# Build: docker build -t tb-toolbox -f envs/toolbox/Dockerfile envs
FROM python:3.12-slim
ARG TARGETARCH=amd64
ARG KUBECTL_VERSION=v1.33.1
ADD --chmod=755 https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${TARGETARCH}/kubectl /usr/local/bin/kubectl
COPY monitor/kmon.py /usr/local/lib/kmon.py
RUN printf '#!/bin/sh\nexec python3 /usr/local/lib/kmon.py "$@"\n' > /usr/local/bin/kmon && chmod 755 /usr/local/bin/kmon
WORKDIR /work
