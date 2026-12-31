FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    CUDA_VISIBLE_DEVICES="" \
    FASTEMBED_CACHE_PATH=/cache \
    HOME=/tmp

RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g; s|http://security.debian.org|https://security.debian.org|g' /etc/apt/sources.list.d/debian.sources \
 && apt-get update -o Acquire::ForceIPv4=true \
 && apt-get install -y -o Acquire::ForceIPv4=true --no-install-recommends ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.lock /app/requirements.lock
RUN pip install --require-hashes --no-deps -r /app/requirements.lock

COPY server.py /app/server.py

RUN useradd --create-home --uid 1000 retrieval \
 && mkdir -p /cache \
 && chown -R retrieval:retrieval /app /cache
USER retrieval

EXPOSE 9110
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "9110"]
