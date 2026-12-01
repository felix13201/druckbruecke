# Druckbrücke – Container-Image
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DRUCKBRUECKE_DATA_DIR=/data \
    DRUCKBRUECKE_HOST=0.0.0.0 \
    DRUCKBRUECKE_PORT=8080

# 7-Zip entpackt EXE- und CAB-Treiberpakete der Hersteller
RUN apt-get update \
 && apt-get install -y --no-install-recommends p7zip-full \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 10001 druckbruecke \
 && useradd --system --uid 10001 --gid 10001 --home-dir /data --shell /usr/sbin/nologin druckbruecke \
 && mkdir -p /data \
 && chown druckbruecke:druckbruecke /data

WORKDIR /app
COPY pyproject.toml README.md ./
COPY druckbruecke ./druckbruecke
RUN pip install . && rm -rf /app/build

USER druckbruecke
VOLUME ["/data"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --start-interval=2s --retries=3 \
  CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4).status == 200 else 1)"
CMD ["druckbruecke", "serve"]
