FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md ./
COPY app ./app
RUN pip install --no-cache-dir -e ".[voice,forecast]" && pip install --no-cache-dir --no-deps silero-vad  # ONNX model only, no torch
COPY scripts ./scripts
COPY db ./db
COPY web ./web
COPY deploy ./deploy
ENV APP_ENV=production HF_HOME=/tmp/hf
EXPOSE 8000
USER nobody
CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
