#!/usr/bin/env python3
"""
Core lookup service: cache-first VIN resolution.

Policy
------
1. VIN in records DB and still fresh          -> serve from DB (no upstream hit)
2. VIN in records DB but due for refresh      -> re-scrape; on upstream failure
                                                 serve the stale copy (graceful)
3. VIN in negative cache within TTL           -> "not found" from cache
4. Otherwise                                  -> scrape bid.cars, store result

Freshness rules (config.py):
  status == 'sold'                -> final, never re-scraped (REFRESH_SOLD_HOURS=0)
  status in ('not_sold','finished') -> re-check after REFRESH_NOT_SOLD_HOURS
  anything else (active/pending)  -> re-check after REFRESH_PENDING_HOURS
  negative answers                -> re-check after NEGATIVE_TTL_HOURS
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Dict, List, Optional

import config
from db import Database, parse_ts, utcnow
from photos import PhotoArchiver
from scraper import NOT_FOUND, BidCarsScraper, ScrapeError

logger = logging.getLogger(__name__)

FINAL_STATUSES = {'sold'}
RELIST_STATUSES = {'not_sold', 'finished', 'archived'}


class UpstreamError(Exception):
    """bid.cars unreachable and no cached copy exists."""


class VinService:
    def __init__(self, db: Database, scraper: BidCarsScraper,
                 archiver: Optional[PhotoArchiver] = None):
        self.db = db
        self.scraper = scraper
        self.archiver = archiver

    # --- freshness ---------------------------------------------------------------

    def _needs_refresh(self, record: Dict) -> bool:
        status = (record.get('status') or '').lower()
        if status in FINAL_STATUSES:
            hours = config.REFRESH_SOLD_HOURS
        elif status in RELIST_STATUSES:
            hours = config.REFRESH_NOT_SOLD_HOURS
        else:
            hours = config.REFRESH_PENDING_HOURS
        if hours <= 0:
            return False
        updated = parse_ts(record.get('updated_at'))
        if updated is None:
            return True
        return utcnow() - updated > timedelta(hours=hours)

    def _negative_is_fresh(self, entry: Dict) -> bool:
        if config.NEGATIVE_TTL_HOURS <= 0:
            return False
        checked = parse_ts(entry.get('last_checked_at'))
        if checked is None:
            return False
        return utcnow() - checked <= timedelta(hours=config.NEGATIVE_TTL_HOURS)

    # --- storage helpers -----------------------------------------------------------

    def _store(self, vin: str, data: Dict) -> None:
        self.db.upsert_record(vin, data)
        self.db.clear_negative(vin)
        if self.archiver and config.ARCHIVE_PHOTOS:
            self.archiver.submit(vin, data.get('photo_urls') or [])

    @staticmethod
    def _payload(vin: str, record: Dict, source: str) -> Dict:
        return {
            'vin': vin,
            'found': True,
            'source': source,
            'first_seen_at': record.get('first_seen_at'),
            'updated_at': record.get('updated_at'),
            'data': record['data'],
        }

    # --- main entry point ------------------------------------------------------------

    def resolve(self, vin: str, force_refresh: bool = False) -> Dict:
        """Resolve one VIN according to the cache policy.

        Returns {'vin', 'found', 'source', 'data', ...}.
        Raises UpstreamError when bid.cars is unreachable and no copy exists.
        """
        self.db.bump_stats(lookups=1)
        record = self.db.get_record(vin)

        if record and not force_refresh and not self._needs_refresh(record):
            self.db.bump_stats(cache_hits=1)
            return self._payload(vin, record, 'cache')

        if record:  # refresh due (or forced)
            self.db.bump_stats(scrapes=1, refreshes=1)
            try:
                fresh = self.scraper.lookup(vin)
            except ScrapeError as exc:
                logger.warning('Refresh failed for %s, serving stale copy: %s', vin, exc)
                self.db.bump_stats(scrape_errors=1, cache_hits=1)
                return self._payload(vin, record, 'cache_stale')
            if fresh is NOT_FOUND:
                # Lot vanished upstream; our archived copy is the whole point.
                self.db.touch_record(vin)
                record = self.db.get_record(vin)
                return self._payload(vin, record, 'cache')
            self._store(vin, fresh)
            stored = self.db.get_record(vin)
            return self._payload(vin, stored, 'refreshed')

        negative = None if force_refresh else self.db.get_negative(vin)
        if negative and self._negative_is_fresh(negative):
            self.db.bump_stats(negative_hits=1)
            return {
                'vin': vin, 'found': False, 'source': 'negative_cache',
                'last_checked_at': negative['last_checked_at'],
                'data': None,
            }

        self.db.bump_stats(scrapes=1)
        try:
            result = self.scraper.lookup(vin)
        except ScrapeError as exc:
            self.db.bump_stats(scrape_errors=1)
            raise UpstreamError(str(exc))

        if result is NOT_FOUND:
            self.db.bump_stats(not_found_live=1)
            self.db.set_negative(vin)
            return {'vin': vin, 'found': False, 'source': 'live', 'data': None}

        self.db.bump_stats(found_live=1)
        self._store(vin, result)
        stored = self.db.get_record(vin)
        return self._payload(vin, stored, 'live')

    # --- batch ------------------------------------------------------------------------

    def resolve_many(self, vins: List[str], force_refresh: bool = False) -> List[Dict]:
        """Resolve a list of (already validated) VINs concurrently.

        Duplicates are resolved once. Output order matches input order.
        Upstream errors become per-VIN error entries instead of failing the batch.
        """
        unique = list(dict.fromkeys(vins))
        results: Dict[str, Dict] = {}
        lock = threading.Lock()

        def work(one_vin: str) -> None:
            try:
                outcome = self.resolve(one_vin, force_refresh=force_refresh)
            except UpstreamError as exc:
                outcome = {
                    'vin': one_vin, 'found': False, 'source': 'error',
                    'error': 'upstream_error', 'message': str(exc), 'data': None,
                }
            except Exception as exc:  # never let one VIN kill the batch
                logger.exception('Unexpected error resolving %s', one_vin)
                outcome = {
                    'vin': one_vin, 'found': False, 'source': 'error',
                    'error': 'internal_error', 'message': str(exc), 'data': None,
                }
            with lock:
                results[one_vin] = outcome

        workers = max(1, min(config.BATCH_WORKERS, len(unique)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='batch') as pool:
            list(pool.map(work, unique))
        return [results[v] for v in vins]


# --- lazy singletons (shared by server.py and warm_cache.py) ----------------------------

_service: Optional[VinService] = None
_service_lock = threading.Lock()


def get_service() -> VinService:
    global _service
    with _service_lock:
        if _service is None:
            database = Database(config.DB_PATH)
            archiver = None
            if config.ARCHIVE_PHOTOS:
                archiver = PhotoArchiver(
                    on_complete=lambda vin, n: database.set_photos_archived(vin, n)
                )
            _service = VinService(database, BidCarsScraper(), archiver)
        return _service
