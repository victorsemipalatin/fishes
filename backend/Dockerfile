FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=5

WORKDIR /app

COPY backend/requirements.txt /app/backend/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip pip install -r /app/backend/requirements.txt \
    && groupadd --system app \
    && useradd --system --gid app --home-dir /app app \
    && mkdir -p /app/data \
    && chown app:app /app/data

COPY --chown=app:app backend/app /app/backend/app
COPY --chown=app:app scripts/docker_bootstrap.py /app/scripts/docker_bootstrap.py

USER app
EXPOSE 8000

CMD ["sh", "-c", "python /app/scripts/docker_bootstrap.py && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
