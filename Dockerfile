# ASA Runtime API image (also used for one-shot bootstrap and reference vendor gateway).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY services ./services
COPY scripts ./scripts
COPY migrations ./migrations

RUN mkdir -p /app/data/logs

EXPOSE 8030

CMD ["python", "-m", "uvicorn", "app.api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8030"]