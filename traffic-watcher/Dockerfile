FROM python:3.13.18-slim-trixie
# iproute2: `ip -j addr` to learn the Pi's addresses and Docker subnets
RUN apt-get update && apt-get install -y --no-install-recommends iproute2 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY watcher ./watcher
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
HEALTHCHECK --interval=60s --timeout=5s --start-period=120s \
  CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:9101/healthz', timeout=4)" || exit 1
CMD ["python", "-m", "watcher"]
