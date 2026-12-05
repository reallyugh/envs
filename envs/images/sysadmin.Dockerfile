# Base image for sysadmin tasks: Debian + the usual inspection tools an operator reaches for.
# Build: docker build -t tb-sysadmin -f envs/images/sysadmin.Dockerfile envs/images
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends procps iproute2 psmisc lsof curl less file vim-tiny \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /root
