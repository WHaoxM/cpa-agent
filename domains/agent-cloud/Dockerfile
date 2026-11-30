FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml ./
COPY contracts ./contracts
COPY services ./services
COPY kernel ./kernel
COPY runtime ./runtime
COPY edge ./edge

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir .

EXPOSE 8010

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/health', timeout=3)"]

CMD ["uvicorn", "edge.http_api:create_app_from_env", "--factory", "--host", "0.0.0.0", "--port", "8010"]
