FROM python:3.13.18-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
COPY otel_demo ./otel_demo
RUN pip install --no-cache-dir uv==0.14.0 \
  && UV_PROJECT_ENVIRONMENT=/usr/local uv sync --locked --no-dev --no-editable --inexact --no-cache \
  && pip uninstall --yes uv \
  && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin demo
USER 10001:10001
ENTRYPOINT ["python", "-m", "otel_demo.main"]
