#!/usr/bin/env python3
"""
Polite bid.cars client.

All outbound traffic goes through a single global rate limiter so the
service never hammers bid.cars no matter how many API threads are running.
Transient failures (network errors, 429/5xx) raise ScrapeError and are
retried with exponential backoff; a definitive "this VIN is not in the
database" answer is returned as NOT_FOUND so the caller can cache it —
the two must never be confused, or a flaky network would poison the
negative cache.
"""
import logging
import random
import re
import threading
import time
from datetime import date, datetime
from typing import Dict, Optional, Tuple, Union

from curl_cffi.requests import Session

import config
from parser import BidCarsParser

logger = logging.getLogger(__name__)

USER_AGENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')

SEARCH_URL = config.BIDCARS_BASE_URL + '/app/search/en/vin-lot/{vin}/false'


class ScrapeError(Exception):
    """Transient upstream failure — retry later, do NOT cache as not-found."""


class _NotFound:
    def __repr__(self):
        return 'NOT_FOUND'


NOT_FOUND = _NotFound()


class RateLimiter:
    """Global token gate: at most one upstream request per interval."""

    def __init__(self, min_interval: float, jitter: float):
        self.min_interval = min_interval
        self.jitter = jitter
        self._lock = threading.Lock()
        self._next_at = 0.0

    def wait(self) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                if now >= self._next_at:
                    delay = self.min_interval + random.uniform(0, self.jitter)
                    self._next_at = now + delay
                    return
                sleep_for = self._next_at - now
            time.sleep(min(sleep_for, 5.0))


def _normalize(value):
    """Recursively convert date/datetime objects to ISO strings for JSON/SQLite."""
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalize(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


class BidCarsScraper:
    def __init__(self, rate_limiter: Optional[RateLimiter] = None):
        self.rate = rate_limiter or RateLimiter(
            config.MIN_REQUEST_INTERVAL, config.RATE_JITTER
        )
        self.parser = BidCarsParser()
        self._local = threading.local()

    def _session(self) -> Session:
        sess = getattr(self._local, 'session', None)
        if sess is None:
            sess = Session(impersonate=config.IMPERSONATE)
            self._local.session = sess
        return sess

    def _get(self, url: str, headers: Dict[str, str]):
        """Rate-limited GET with retries and exponential backoff."""
        last_error: Optional[str] = None
        for attempt in range(config.SCRAPE_RETRIES):
            if attempt:
                backoff = config.SCRAPE_BACKOFF_BASE * (2 ** (attempt - 1))
                logger.warning('Retry %d for %s in %.1fs (%s)',
                               attempt, url, backoff, last_error)
                time.sleep(backoff)
            self.rate.wait()
            try:
                response = self._session().get(
                    url, headers=headers, timeout=config.REQUEST_TIMEOUT
                )
            except Exception as exc:  # network/TLS/timeout
                last_error = f'{type(exc).__name__}: {exc}'
                # A broken session shouldn't poison every later request
                self._local.session = None
                continue
            if response.status_code in (429, 500, 502, 503, 504):
                last_error = f'HTTP {response.status_code}'
                continue
            return response
        raise ScrapeError(f'{url} failed after {config.SCRAPE_RETRIES} attempts: {last_error}')

    # --- high level API ---------------------------------------------------------

    def search_vin(self, vin: str) -> Union[str, _NotFound]:
        """Ask bid.cars whether a VIN exists. Returns the lot URL or NOT_FOUND."""
        response = self._get(
            SEARCH_URL.format(vin=vin),
            headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'},
        )
        if response.status_code != 200:
            raise ScrapeError(f'search returned HTTP {response.status_code}')
        try:
            data = response.json()
        except Exception as exc:
            raise ScrapeError(f'search returned non-JSON response: {exc}')
        if data.get('results', 0) == 0:
            return NOT_FOUND
        url = data.get('url')
        if not url:
            raise ScrapeError('search reported a match but returned no URL')
        return url

    def fetch_lot(self, url: str) -> Tuple[Optional[Dict], str]:
        """Fetch and parse a lot page. Returns (record, url)."""
        lot_info = extract_lot_info(url)
        if not lot_info:
            raise ScrapeError(f'could not extract lot id from URL: {url}')
        prefix, lot_id = lot_info

        response = self._get(url, headers={
            'User-Agent': USER_AGENT,
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.9',
        })
        if response.status_code in (404, 410):
            # Lot page is gone even though search knew it — treat as parse-empty
            logger.warning('Lot page %s returned HTTP %d', url, response.status_code)
            return None, url
        if response.status_code != 200:
            raise ScrapeError(f'lot page returned HTTP {response.status_code}')

        record = self.parser.parse(response.text, lot_id, prefix)
        if record is None:
            raise ScrapeError(f'parser could not extract data from {url}')
        return _normalize(record), url

    def lookup(self, vin: str) -> Union[Dict, _NotFound]:
        """Full pipeline: search → fetch lot → parsed record (or NOT_FOUND)."""
        found = self.search_vin(vin)
        if found is NOT_FOUND:
            return NOT_FOUND
        record, url = self.fetch_lot(found)
        if record is None:
            # Search says the VIN exists but the lot page is gone; better to
            # report not found than to cache a husk. Not negative-cached long
            # because callers treat None-data as transient (see service.py).
            return NOT_FOUND
        record.setdefault('url', url)
        return record


def extract_lot_info(url: str) -> Optional[Tuple[str, int]]:
    """https://bid.cars/en/lot/0-43890783/... -> ('0', 43890783)"""
    match = re.search(r'/lot/(\d)-(\d+)', url)
    if match:
        return match.group(1), int(match.group(2))
    return None
