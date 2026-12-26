# Hargent: API + chat UI in one image. Data (SQLite, checkpoints, secret key) lives in /data.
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

FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src/ src/
COPY --from=ui /src/src/hargent/static/ src/hargent/static/
RUN uv sync --frozen --no-dev --no-editable

RUN useradd --create-home --uid 1000 hargent && mkdir /data && chown hargent /data
USER hargent
ENV PATH="/app/.venv/bin:$PATH" HARGENT_DATA_DIR=/data
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
# Loads /app/hargent.yaml when present (mount yours there, or set HARGENT_CONFIG).
CMD ["hargent", "serve", "--host", "0.0.0.0", "--port", "8000"]
