FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        nodejs ffmpeg curl ca-certificates smbclient cifs-utils && \
    ARCH="$(dpkg --print-architecture)" && \
    if [ "$ARCH" = "amd64" ]; then \
        apt-get install -y --no-install-recommends intel-media-va-driver vainfo || true; \
        GO2RTC_BIN="go2rtc_linux_amd64"; \
    else \
        GO2RTC_BIN="go2rtc_linux_arm64"; \
    fi && \
    curl -fL --retry 3 -o /usr/local/bin/go2rtc "https://github.com/AlexxIT/go2rtc/releases/latest/download/${GO2RTC_BIN}" && \
    chmod +x /usr/local/bin/go2rtc && \
    pip install --no-cache-dir --upgrade opencv-python-headless onnxruntime numpy && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY app /app
COPY run.sh /run.sh
RUN chmod +x /run.sh

EXPOSE 3033
CMD ["/run.sh"]
