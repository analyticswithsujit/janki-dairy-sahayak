# One-container demo deployment for Hugging Face Spaces (free CPU tier: 2 vCPU, 16 GB RAM).
# App + Postgres in one container. Storage is not persistent: every restart starts from fresh
# synthetic data. For a real shop, point DATABASE_URL at a managed Postgres and use the main Dockerfile.
# Ubuntu 24.04 ships Python 3.12, Postgres 16 and ffmpeg, the same versions CI tests against.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv ffmpeg postgresql ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# Spaces run the container as uid 1000 (Ubuntu's image already has "ubuntu" there; rename it).
RUN usermod -l user -d /home/user -m ubuntu && groupmod -n user ubuntu
RUN python3 -m venv /opt/venv && chown -R user /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /home/user/app
RUN chown user:user /home/user/app   # the app writes exports/ here

COPY --chown=user pyproject.toml README.md ./
COPY --chown=user app ./app
RUN pip install --no-cache-dir ".[voice,forecast]" onnxruntime \
 && pip install --no-cache-dir --no-deps silero-vad
COPY --chown=user scripts ./scripts
COPY --chown=user db ./db
COPY --chown=user web ./web
COPY --chown=user deploy/hf-space/entrypoint.sh ./entrypoint.sh

USER user
ENV HOME=/home/user HF_HOME=/home/user/.cache/huggingface APP_ENV=demo PRELOAD_STT=true \
    LOG_FORMAT=json PYTHONUNBUFFERED=1
EXPOSE 7860
CMD ["bash", "./entrypoint.sh"]
