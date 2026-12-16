# Email Labeler image. Build context: the repository root (see .dockerignore).
#   docker build -f docker/Dockerfile -t email-labeler .
FROM python:3.14-slim AS build
RUN pip install --no-cache-dir "uv>=0.13,<0.14"
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /build
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src/ src/
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.14-slim AS runtime
RUN useradd --system --uid 10001 --no-create-home app
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 EMAIL_LABELER_CONFIG=/app/config.yaml
USER app
EXPOSE 5000
# Liveness probe: hits the dependency-free /health/live so the container is marked
# unhealthy only when it stops serving HTTP, not when an upstream (Gmail) is down.
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:5000/health/live', timeout=4).status == 200 else 1)"]
ENTRYPOINT ["uvicorn", "--factory", "email_labeler.main:app_from_environment", "--host", "0.0.0.0", "--port", "5000", "--proxy-headers", "--forwarded-allow-ips", "*"]
