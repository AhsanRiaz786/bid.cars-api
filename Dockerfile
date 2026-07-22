FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Archive lives on a volume so upgrades never lose data
ENV DB_PATH=/data/bidcars.db \
    PHOTOS_DIR=/data/photos
VOLUME /data

EXPOSE 8000

HEALTHCHECK --interval=60s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

# Single worker on purpose: the global rate limiter and SQLite connection
# pool live in-process. Scraping is I/O-bound, so threads provide all the
# concurrency this workload needs (~2-3 lookups/minute average).
CMD ["gunicorn", "-w", "1", "--threads", "16", "--timeout", "120", "-b", "0.0.0.0:8000", "server:app"]
