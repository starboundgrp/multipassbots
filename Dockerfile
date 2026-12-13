# Secure Multi-Stage Docker Build for Discord Bots
# This configuration prevents credential exposure and follows security best practices

ARG PYTHON_VERSION=3.11
FROM python:${PYTHON_VERSION}-slim as base

# Security: Create non-root user for running applications
RUN groupadd -r botuser && useradd -r -g botuser -s /bin/bash -c "Bot User" botuser

# Install system dependencies with minimal attack surface
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    ffmpeg \
    git \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && apt-get clean

# Security: Set working directory and proper ownership
WORKDIR /app
RUN chown -R botuser:botuser /app

# Install Python dependencies first (better caching)
COPY requirements.txt /app/
RUN pip install --no-cache-dir --upgrade pip setuptools wheel \
    && pip install --no-cache-dir -r requirements.txt \
    && pip cache purge

# Production stage
FROM base as production

# Security: Copy application code with proper ownership
COPY --chown=botuser:botuser . /app/

# Security: Remove sensitive files from image
RUN rm -f /app/**/.env* /app/**/*.key /app/**/*.pem /app/**/.secret* 2>/dev/null || true

# Security: Set secure permissions
RUN find /app -type f -name "*.py" -exec chmod 644 {} \; \
    && find /app -type d -exec chmod 755 {} \; \
    && chmod 750 /app

# Security: Create logs directory with proper permissions  
RUN mkdir -p /app/logs /app/data \
    && chown -R botuser:botuser /app/logs /app/data \
    && chmod 755 /app/logs /app/data

# Security: Switch to non-root user
USER botuser

# Health check for monitoring
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD python -c "import requests; requests.get('http://localhost:8080/health', timeout=5)" || exit 1

# Security: Run with limited privileges
CMD ["python", "-u", "main.py"]

# Development stage (for local testing only)
FROM base as development
RUN pip install --no-cache-dir pytest black flake8 mypy
COPY --chown=botuser:botuser . /app/
USER botuser
CMD ["python", "-u", "main.py"]