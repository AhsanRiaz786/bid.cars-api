#!/usr/bin/env python3
"""
Central configuration for the VIN Lookup service.

Every knob is driven by an environment variable so the same image can be
tuned in production (docker-compose env_file) without code changes.
"""
import os


def _bool(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ('1', 'true', 'yes', 'on')


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


# --- HTTP server -----------------------------------------------------------
PORT = _int('PORT', 8000)

# If set, every /api/* request must carry this key in the X-API-Key header
# (or ?api_key= query param). Leave empty for local development only.
API_KEY = os.environ.get('API_KEY', '').strip()

# --- Storage ----------------------------------------------------------------
DB_PATH = os.environ.get('DB_PATH', os.path.join('data', 'bidcars.db'))

# --- Cache / refresh policy --------------------------------------------------
# How long a "VIN not found" answer is trusted before we ask bid.cars again.
# A VIN that wasn't listed yesterday may be listed tomorrow, so this must not
# be permanent — but 96% of lookups are misses, so it must not be zero either.
NEGATIVE_TTL_HOURS = _int('NEGATIVE_TTL_HOURS', 168)  # 7 days

# A record whose auction hasn't concluded yet (no sold/not_sold status) is
# re-scraped on access once it's older than this, so the DB converges to the
# final sale price.
REFRESH_PENDING_HOURS = _int('REFRESH_PENDING_HOURS', 72)  # 3 days

# A "not sold" car may be relisted and sold later; re-check occasionally.
REFRESH_NOT_SOLD_HOURS = _int('REFRESH_NOT_SOLD_HOURS', 336)  # 14 days

# Sold records are historical fact — never re-scraped (0 = never).
REFRESH_SOLD_HOURS = _int('REFRESH_SOLD_HOURS', 0)

# --- Outbound scraping -------------------------------------------------------
# Global minimum interval between requests to bid.cars, across all threads.
# 1 req/sec supports ~86k upstream requests/day — far beyond the ~3-4k/day
# this workload needs after caching, while staying polite.
MIN_REQUEST_INTERVAL = _float('MIN_REQUEST_INTERVAL', 1.0)
RATE_JITTER = _float('RATE_JITTER', 0.4)          # random extra 0..N seconds
REQUEST_TIMEOUT = _int('REQUEST_TIMEOUT', 20)      # per-request timeout (s)
SCRAPE_RETRIES = _int('SCRAPE_RETRIES', 3)         # attempts per request
SCRAPE_BACKOFF_BASE = _float('SCRAPE_BACKOFF_BASE', 2.0)  # 2s, 4s, 8s...
IMPERSONATE = os.environ.get('IMPERSONATE', 'chrome120')

# Override for testing or routing through a forward proxy.
BIDCARS_BASE_URL = os.environ.get('BIDCARS_BASE_URL', 'https://bid.cars').rstrip('/')

# --- Batch endpoint ----------------------------------------------------------
BATCH_MAX = _int('BATCH_MAX', 100)      # max VINs per /api/batch call
BATCH_WORKERS = _int('BATCH_WORKERS', 4)  # concurrent resolvers (share rate limit)

# --- Photo archiving ---------------------------------------------------------
# When enabled, photos of newly captured records are downloaded to disk so
# they survive even if bid.cars removes the lot. Off by default (URLs are
# always stored either way).
ARCHIVE_PHOTOS = _bool('ARCHIVE_PHOTOS', False)
PHOTOS_DIR = os.environ.get('PHOTOS_DIR', os.path.join('data', 'photos'))
PHOTO_WORKERS = _int('PHOTO_WORKERS', 2)
PHOTO_MIN_INTERVAL = _float('PHOTO_MIN_INTERVAL', 0.25)
