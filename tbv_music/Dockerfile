FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive

RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg curl ca-certificates && \
    rm -rf /var/lib/apt/lists/* && \
    pip install --no-cache-dir --upgrade aiohttp yt-dlp smbprotocol

WORKDIR /app
COPY app.py /app/app.py
COPY static /app/static

EXPOSE 8099
CMD ["python3", "/app/app.py"]
