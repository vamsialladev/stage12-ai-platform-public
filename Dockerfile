# The gateway against MOCK providers. No key is needed and none is copied in (.env is in .dockerignore).
# Build:  docker build -t stage12-ai-platform .
# Run:    docker run --rm -p 8000:8000 stage12-ai-platform
# Check:  http://localhost:8000/healthz
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    AIP_PROVIDER_MODE=mock

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY src ./src
COPY config ./config
COPY gate/gate.toml gate/dev_cases.jsonl ./gate/
COPY contracts ./contracts

RUN useradd --create-home --uid 10001 gateway
USER gateway

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status == 200 else 1)"]

CMD ["uvicorn", "aiplatform.app:create", "--factory", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8000"]
