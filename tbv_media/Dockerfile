FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive \
    DENO_DIR=/opt/deno_cache

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        ffmpeg curl ca-certificates git unzip && \
    ARCH="$(uname -m)" && \
    case "$ARCH" in \
        x86_64|amd64) \
            DENO_ARCH="x86_64-unknown-linux-gnu"; \
            apt-get install -y --no-install-recommends intel-media-va-driver || true ;; \
        aarch64|arm64) \
            DENO_ARCH="aarch64-unknown-linux-gnu" ;; \
        *) \
            echo "Unsupported architecture: $ARCH" >&2; exit 1 ;; \
    esac && \
    curl -fL --retry 3 -o /tmp/deno.zip \
        "https://github.com/denoland/deno/releases/latest/download/deno-${DENO_ARCH}.zip" && \
    unzip -o /tmp/deno.zip -d /usr/local/bin && \
    chmod +x /usr/local/bin/deno && \
    rm -f /tmp/deno.zip && \
    pip install --no-cache-dir --upgrade \
        aiohttp "yt-dlp[default]" bgutil-ytdlp-pot-provider smbprotocol && \
    git clone --depth 1 https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git /opt/bgutil-pot && \
    cd /opt/bgutil-pot/server && \
    (deno install --allow-scripts=npm:canvas --frozen || deno install --allow-scripts=npm:canvas) && \
    rm -rf /opt/bgutil-pot/.git /var/lib/apt/lists/*

WORKDIR /app
COPY app.py /app/app.py
COPY static /app/static
COPY run.sh /app/run.sh
RUN chmod +x /app/run.sh

EXPOSE 8099
CMD ["/app/run.sh"]
