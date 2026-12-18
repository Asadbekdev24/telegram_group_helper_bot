FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
RUN pip install . && mkdir -p /app/data

# The SQLite database lives in /app/data (DB_PATH=data/bot.db). Mount a volume there:
# `./data:/app/data` in docker-compose, or a Railway Volume with mount path /app/data.
# (No VOLUME instruction: Railway rejects it. The container runs as root because a Railway
# Volume is mounted root-owned and a non-root user could not write to it.)
CMD ["python", "-m", "app"]
