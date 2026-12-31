# Hargent: API + chat UI + worker in one image (with Postgres, Redis and OpenTelemetry support). Data with SQLite (database,
# checkpoints, secret key) lives in /data.
# Build from the repository root: docker build -f deploy/Dockerfile -t hargent .

FROM node:22-slim AS ui
RUN corepack enable
WORKDIR /src/ui
COPY ui/package.json ui/pnpm-lock.yaml ui/pnpm-workspace.yaml ui/tsconfig.base.json ./
COPY ui/apps/chat/package.json apps/chat/
COPY ui/packages/react/package.json packages/react/
RUN pnpm install --frozen-lockfile
COPY ui/ ./
RUN pnpm build                       # writes /src/src/hargent/static

# Installs Hargent and its dependencies into /app/.venv; uv's cache stays out of the image.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --extra postgres --extra redis --extra otel --no-install-project
COPY src/ src/
COPY --from=ui /src/src/hargent/static/ src/hargent/static/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --extra postgres --extra redis --extra otel --no-editable

# Runs from the virtual environment only, on the same Python and Debian as the build stage.
FROM python:3.13-slim-bookworm
# git: skills imported from Git and plugin catalogs given as Git URLs
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --uid 1000 hargent && mkdir /data && chown hargent /data
COPY --from=build /app/.venv /app/.venv
WORKDIR /app
USER hargent
ENV PATH="/app/.venv/bin:$PATH" HARGENT_DATA_DIR=/data
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
# Loads /app/hargent.yaml when present (mount yours there, or set HARGENT_CONFIG).
CMD ["hargent", "serve", "--host", "0.0.0.0", "--port", "8000"]
