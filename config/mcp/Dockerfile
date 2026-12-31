# Miyori MCP sidecars — one image, five entrypoints.
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/tmp

# ffmpeg for the media server (frame sampling). Switch Debian sources to HTTPS first
# because plain :80 HTTP mirrors may be blocked/timeout on restricted networks.
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g; s|http://security.debian.org|https://security.debian.org|g' /etc/apt/sources.list.d/debian.sources \
 && apt-get update -o Acquire::ForceIPv4=true \
 && apt-get install -y -o Acquire::ForceIPv4=true --no-install-recommends ffmpeg ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.lock /app/requirements.lock
RUN pip install --require-hashes --no-deps -r /app/requirements.lock

COPY miyori_mcp /app/miyori_mcp

# Non-root, and /workspace is a mount point owned by the operator.
RUN useradd --create-home --uid 10001 mcp \
 && mkdir -p /workspace /out \
 && chown -R mcp:mcp /app /workspace /out
USER mcp

# No default CMD: compose picks the module. Healthcheck is per-service.
