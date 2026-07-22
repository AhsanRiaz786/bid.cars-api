#!/usr/bin/env python3
"""
Optional photo archiver.

When ARCHIVE_PHOTOS=true, photos of newly captured records are downloaded to
PHOTOS_DIR/<vin>/ in a small background pool so the API response is never
blocked on image downloads. Photo URLs are stored in the record either way;
archiving just makes them survive bid.cars removing the lot.
"""
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, List, Optional

from curl_cffi.requests import Session

import config

logger = logging.getLogger(__name__)

_EXT_RE = re.compile(r'\.(jpe?g|png|webp)(?:$|\?)', re.IGNORECASE)


class PhotoArchiver:
    def __init__(self, photos_dir: Optional[str] = None,
                 on_complete: Optional[Callable[[str, int], None]] = None):
        self.photos_dir = photos_dir or config.PHOTOS_DIR
        self.on_complete = on_complete  # callback(vin, archived_count)
        self._pool: Optional[ThreadPoolExecutor] = None  # created on first submit
        self._pool_lock = threading.Lock()
        self._lock = threading.Lock()
        self._last_fetch = 0.0
        self._local = threading.local()

    def _session(self) -> Session:
        sess = getattr(self._local, 'session', None)
        if sess is None:
            sess = Session(impersonate=config.IMPERSONATE)
            self._local.session = sess
        return sess

    def _throttle(self) -> None:
        with self._lock:
            wait = self._last_fetch + config.PHOTO_MIN_INTERVAL - time.monotonic()
            self._last_fetch = max(time.monotonic(), self._last_fetch) + config.PHOTO_MIN_INTERVAL
        if wait > 0:
            time.sleep(wait)

    def vin_dir(self, vin: str) -> str:
        return os.path.join(self.photos_dir, vin)

    def list_archived(self, vin: str) -> List[str]:
        directory = self.vin_dir(vin)
        if not os.path.isdir(directory):
            return []
        return sorted(
            f for f in os.listdir(directory)
            if os.path.isfile(os.path.join(directory, f)) and not f.endswith('.part')
        )

    def submit(self, vin: str, urls: List[str]) -> None:
        """Queue background download of all photos for a VIN (idempotent)."""
        if not urls:
            return
        with self._pool_lock:
            if self._pool is None:
                self._pool = ThreadPoolExecutor(
                    max_workers=config.PHOTO_WORKERS, thread_name_prefix='photo'
                )
        self._pool.submit(self._archive_vin, vin, urls)

    def _archive_vin(self, vin: str, urls: List[str]) -> None:
        directory = self.vin_dir(vin)
        os.makedirs(directory, exist_ok=True)
        saved = len(self.list_archived(vin))
        for index, url in enumerate(urls):
            ext_match = _EXT_RE.search(url)
            ext = (ext_match.group(1).lower() if ext_match else 'jpg').replace('jpeg', 'jpg')
            path = os.path.join(directory, f'{index:03d}.{ext}')
            if os.path.exists(path):
                continue
            try:
                self._throttle()
                response = self._session().get(
                    url, timeout=config.REQUEST_TIMEOUT,
                    headers={'Referer': 'https://bid.cars/'},
                )
                if response.status_code == 200 and response.content:
                    tmp = path + '.part'
                    with open(tmp, 'wb') as fh:
                        fh.write(response.content)
                    os.replace(tmp, path)
                    saved += 1
                else:
                    logger.warning('Photo %s returned HTTP %d', url, response.status_code)
            except Exception as exc:
                logger.warning('Photo download failed %s: %s', url, exc)
        if self.on_complete:
            try:
                self.on_complete(vin, saved)
            except Exception:
                logger.exception('photo on_complete callback failed for %s', vin)

    def shutdown(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False)
