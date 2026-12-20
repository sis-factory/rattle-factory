# One image for every process and every environment; only settings differ.
FROM ghcr.io/astral-sh/uv:0.13.5 AS uv
FROM docker.io/library/python:3.15.3-slim-trixie AS build
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
# Local development adds the tool that restarts programs when code changes.
ARG EXTRA=
RUN UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-default-groups --no-cache $EXTRA

FROM docker.io/library/python:3.15.3-slim-trixie
WORKDIR /app
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY --from=build /app/.venv .venv
COPY contracts contracts
COPY decisions decisions
COPY security security
COPY gateway gateway
COPY connectors connectors
COPY orchestrator orchestrator
COPY apps apps
# For x86-64. Other processors run it through the emulator of their Linux.
COPY --chmod=0555 rattle/built/permissions rattle/permissions
USER 10001:10001
