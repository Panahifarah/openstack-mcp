# syntax=docker/dockerfile:1
#
# OCI image of the OpenStack MCP server: non-root, no build tools, root filesystem may be read-only.
# Pattern from https://github.com/astral-sh/uv-docker-example (multistage.Dockerfile). Both bases are
# Python 3.13 on Debian trixie with the interpreter at /usr/local/bin/python3, so the virtual
# environment built in the first stage runs unchanged in the second. Update the digests together.
#
#   docker build -t openstack-mcp .
#   docker run --rm -i --read-only --cap-drop ALL --security-opt no-new-privileges \
#     -v ~/.config/openstack/clouds.yaml:/etc/openstack/clouds.yaml:ro -e OS_CLOUD=mycloud openstack-mcp

ARG UV_IMAGE=ghcr.io/astral-sh/uv:python3.13-trixie-slim@sha256:9e39bc6371dd6bbbff46f98f7228ad4aa0ba50a4082055908b4344f205c49e00
ARG PYTHON_IMAGE=python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

FROM ${UV_IMAGE} AS builder
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1 \
    UV_PYTHON_DOWNLOADS=0
WORKDIR /app
# Dependencies first, from the lock file only, so source changes do not rebuild this layer.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
# --no-editable: the project is installed into the venv, so /app/src is not needed at run time.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-editable

FROM ${PYTHON_IMAGE}
LABEL org.opencontainers.image.title="openstack-mcp" \
      org.opencontainers.image.description="Secure, scope-aware Model Context Protocol server for OpenStack" \
      org.opencontainers.image.licenses="Apache-2.0"
# Debian security fixes published after the pinned base was built: the digest pins the starting point,
# this brings it up to date, so two builds on different days may differ in OS package versions.
# The server never runs pip; the base image's copy (with its vendored urllib3 and msgpack) only adds
# scanner findings and a package installer for an intruder.
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 10001 mcp \
 && useradd --system --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent \
      --shell /usr/sbin/nologin mcp \
 && rm -rf /usr/local/lib/python3.13/site-packages/pip /usr/local/lib/python3.13/site-packages/pip-*.dist-info \
      /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.13
# Owned by root and not writable by the server's user.
COPY --from=builder /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp
USER 10001:10001
# openstacksdk reads clouds.yaml from /etc/openstack/ (mount it read-only) or ~/.config/openstack/.
ENTRYPOINT ["openstack-mcp"]
