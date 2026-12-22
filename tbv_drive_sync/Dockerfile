FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive

RUN apt-get update && \
    apt-get install -y --no-install-recommends rclone ffmpeg curl ca-certificates && \
    pip install --no-cache-dir --upgrade telethon && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY drive_sync.py /app/drive_sync.py
COPY tbv_drive_sync.html /app/tbv_drive_sync.html

EXPOSE 8098
CMD ["python3", "/app/drive_sync.py"]
