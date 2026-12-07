# Multi-environment, zero-secret container for Northstar Cloud Handbook RAG (ECS Fargate)
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    GRADIO_ANALYTICS_ENABLED=False \
    APP_HOST=0.0.0.0 \
    APP_PORT=7860

WORKDIR /app

# Install runtime dependencies first for better Docker layer caching
COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip \
    && pip install -r /app/requirements.txt

# Copy only application code (never `.env`, `infra/`, `tests/`, or AWS credentials)
COPY app/ /app/app/

# Run as a non-root user for container security best practice
RUN useradd --create-home --shell /usr/sbin/nologin appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 7860

CMD ["python", "-m", "app.ui"]
