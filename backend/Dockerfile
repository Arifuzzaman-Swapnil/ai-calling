FROM python:3.12-slim AS builder

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Install uv for fast dependency resolution and installation
RUN pip install uv

# Copy requirements and install
COPY requirements.txt .
RUN uv pip install --system --no-cache -r requirements.txt

# Create the final lean image
FROM python:3.12-slim

WORKDIR /app

# Install runtime dependencies (libpq is needed for psycopg2)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy installed python packages from builder
COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Copy application code
COPY . /app/

# Release identity (Phase 2, 2M): stamped at build time, surfaced via /api/meta and
# /voice/meta, Sentry release tags, and structured logs.
ARG GIT_SHA=""
ARG BUILD_TIME=""
ENV GIT_SHA=${GIT_SHA}
ENV BUILD_TIME=${BUILD_TIME}

# Environment variables
ENV PYTHONUNBUFFERED=1
ENV DJANGO_SETTINGS_MODULE="config.settings"

# Drop root (S0-6). The app writes to MEDIA_ROOT (recordings, KB uploads) and STATIC_ROOT at
# runtime, and Celery Beat writes its schedule file — create and chown those before switching
# user. Named volumes mounted over these paths inherit the image directory's ownership, so the
# chown has to happen here rather than at run time. Beat is pointed at a writable schedule path
# via --schedule in docker-compose; its default is the (now non-writable) working directory.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/media /app/staticfiles \
    && chown -R appuser:appuser /app
USER appuser

# Expose standard port for Django/FastAPI (Gunicorn usually 8000, Uvicorn 8001)
EXPOSE 8000 8001

# Default command (can be overridden in docker-compose)
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3"]
