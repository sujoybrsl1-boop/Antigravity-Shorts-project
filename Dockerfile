FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    fonts-dejavu-core \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt requirements-google-sdk.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements-google-sdk.txt

COPY config ./config
COPY src ./src
COPY scripts ./scripts

ENV PYTHONPATH=/app/src:/app
ENV DASHBOARD_HOST=0.0.0.0
ENV DASHBOARD_PORT=8787

EXPOSE 8787

CMD ["python", "-m", "shorts_automation.pipeline", "dashboard"]
