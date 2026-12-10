# Miyori MCP sidecars — one image, five entrypoints.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# ffmpeg for the media server (frame sampling). Nothing else needs a system package.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt

COPY miyori_mcp /app/miyori_mcp

# Non-root, and /workspace is a mount point owned by the operator.
RUN useradd --create-home --uid 10001 mcp \
 && mkdir -p /workspace /out \
 && chown -R mcp:mcp /app /workspace /out
USER mcp

# No default CMD: compose picks the module. Healthcheck is per-service.
