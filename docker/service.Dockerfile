# syntax=docker/dockerfile:1.7
# One Dockerfile for every service:  docker build -f docker/service.Dockerfile --build-arg SERVICE=users .
ARG PYTHON_IMAGE=python:3.12-slim-trixie
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.32

FROM ${UV_IMAGE} AS uv

# ---------------------------------------------------------------- build stage
FROM ${PYTHON_IMAGE} AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
ARG SERVICE
RUN test -n "$SERVICE" || (echo "SERVICE build-arg is required" && false)

# Dependencies first (cached unless the lockfile or manifests change).
COPY pyproject.toml uv.lock ./
COPY libs/shop-common/pyproject.toml libs/shop-common/pyproject.toml
COPY services/users/pyproject.toml services/users/pyproject.toml
COPY services/catalog/pyproject.toml services/catalog/pyproject.toml
COPY services/orders/pyproject.toml services/orders/pyproject.toml
COPY services/notifications/pyproject.toml services/notifications/pyproject.toml
COPY tests/e2e/pyproject.toml tests/e2e/pyproject.toml
# Optional `--secret id=ca,src=...` lets builds work behind a TLS-intercepting proxy.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=ca,required=false \
    if [ -s /run/secrets/ca ]; then export SSL_CERT_FILE=/run/secrets/ca; fi; \
    uv sync --frozen --no-dev --package "${SERVICE}-service" --no-install-workspace

# Then the shared library itself (non-editable, so the venv is self-contained).
COPY libs/shop-common libs/shop-common
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=ca,required=false \
    if [ -s /run/secrets/ca ]; then export SSL_CERT_FILE=/run/secrets/ca; fi; \
    uv sync --frozen --no-dev --package "${SERVICE}-service" --no-editable

# -------------------------------------------------------------- runtime stage
FROM ${PYTHON_IMAGE} AS runtime
ARG SERVICE
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    SERVICE_NAME=${SERVICE}
# Pick up Debian security fixes released after the base image was built (CI images are
# scanned by Trivy and must have no fixable HIGH/CRITICAL CVEs). APT_UPGRADE=false only
# for offline/sandboxed local builds.
ARG APT_UPGRADE=true
RUN if [ "$APT_UPGRADE" = "true" ]; then \
      apt-get update --error-on=any \
      && apt-get upgrade -y --no-install-recommends \
      && rm -rf /var/lib/apt/lists/*; \
    fi
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
COPY --from=builder /opt/venv /opt/venv
WORKDIR /srv
COPY --chown=app:app services/${SERVICE}/alembic.ini ./alembic.ini
COPY --chown=app:app services/${SERVICE}/migrations ./migrations
COPY --chown=app:app services/${SERVICE}/app ./app
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"]
# Same image runs: the API (default), `alembic upgrade head` (migration task) and
# `python -m shop_common.db_bootstrap` (one-off DB bootstrap task).
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header", "--timeout-graceful-shutdown", "20"]
