FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:3.13.18-slim-trixie AS deps
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
COPY packages/core/pyproject.toml packages/core/pyproject.toml
COPY apps/api/pyproject.toml apps/api/pyproject.toml
COPY apps/worker/pyproject.toml apps/worker/pyproject.toml

FROM deps AS api-build
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-workspace --package sales-api
COPY packages/core packages/core
COPY apps/api apps/api
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --package sales-api

FROM deps AS worker-build
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-workspace --package sales-worker
COPY packages/core packages/core
COPY apps/worker apps/worker
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --package sales-worker

FROM scratch AS project-files
COPY alembic.ini /app/alembic.ini
COPY migrations /app/migrations
COPY seeds /app/seeds
COPY evals /app/evals
COPY sim/planted_failures.yaml /app/sim/planted_failures.yaml
COPY kb /app/kb

FROM python:3.13.18-slim-trixie AS runtime
RUN useradd --system --uid 10001 --home-dir /app --no-create-home app
WORKDIR /app
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

FROM runtime AS api
COPY --from=api-build /app/.venv /app/.venv
COPY --from=project-files /app /app
ARG APP_VERSION=dev
ENV APP_VERSION=$APP_VERSION
USER app
EXPOSE 8000
CMD ["uvicorn", "sales_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]

FROM runtime AS worker
COPY --from=worker-build /app/.venv /app/.venv
COPY --from=project-files /app /app
ARG APP_VERSION=dev
ENV APP_VERSION=$APP_VERSION
USER app
CMD ["python", "-m", "sales_worker.main"]
