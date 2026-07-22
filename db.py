#!/usr/bin/env python3
"""
SQLite persistence layer.

Three tables:
  records        — every auction record ever captured (permanent archive)
  negative_cache — VINs bid.cars did not know, with last-checked timestamp
  daily_stats    — per-day counters for the /api/stats endpoint

SQLite in WAL mode comfortably handles this workload (~100k lookups/month,
mostly reads); no external database server to run or pay for.
"""
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Dict, List, Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    vin             TEXT PRIMARY KEY,
    lot             TEXT,
    lot_id          INTEGER,
    auction         TEXT,
    url             TEXT,
    status          TEXT,
    final_bid       REAL,
    sale_date       TEXT,
    data            TEXT NOT NULL,
    photo_count     INTEGER NOT NULL DEFAULT 0,
    photos_archived INTEGER NOT NULL DEFAULT 0,
    first_seen_at   TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_records_auction ON records(auction);
CREATE INDEX IF NOT EXISTS idx_records_status  ON records(status);

CREATE TABLE IF NOT EXISTS negative_cache (
    vin             TEXT PRIMARY KEY,
    last_checked_at TEXT NOT NULL,
    check_count     INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS daily_stats (
    day            TEXT PRIMARY KEY,
    lookups        INTEGER NOT NULL DEFAULT 0,
    cache_hits     INTEGER NOT NULL DEFAULT 0,
    negative_hits  INTEGER NOT NULL DEFAULT 0,
    scrapes        INTEGER NOT NULL DEFAULT 0,
    scrape_errors  INTEGER NOT NULL DEFAULT 0,
    found_live     INTEGER NOT NULL DEFAULT 0,
    not_found_live INTEGER NOT NULL DEFAULT 0,
    refreshes      INTEGER NOT NULL DEFAULT 0
);
"""

_STAT_FIELDS = frozenset(
    ['lookups', 'cache_hits', 'negative_hits', 'scrapes',
     'scrape_errors', 'found_live', 'not_found_live', 'refreshes']
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def parse_ts(value: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class Database:
    """Thread-safe SQLite wrapper (one connection per thread, WAL mode)."""

    def __init__(self, path: str):
        self.path = path
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        self._local = threading.local()
        with self._conn() as conn:
            conn.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, 'conn', None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=15)
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('PRAGMA synchronous=NORMAL')
            conn.execute('PRAGMA busy_timeout=15000')
            self._local.conn = conn
        return conn

    # --- records -------------------------------------------------------------

    def get_record(self, vin: str) -> Optional[Dict]:
        row = self._conn().execute(
            'SELECT * FROM records WHERE vin = ?', (vin,)
        ).fetchone()
        if not row:
            return None
        rec = dict(row)
        rec['data'] = json.loads(rec['data'])
        return rec

    def upsert_record(self, vin: str, data: Dict, photos_archived: int = 0) -> None:
        now = _iso(utcnow())
        payload = json.dumps(data, default=str)
        photos = data.get('photo_urls') or []
        sale_date = data.get('sale_date')
        self._conn().execute(
            """
            INSERT INTO records (vin, lot, lot_id, auction, url, status, final_bid,
                                 sale_date, data, photo_count, photos_archived,
                                 first_seen_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(vin) DO UPDATE SET
                lot             = excluded.lot,
                lot_id          = excluded.lot_id,
                auction         = excluded.auction,
                url             = excluded.url,
                status          = excluded.status,
                final_bid       = excluded.final_bid,
                sale_date       = excluded.sale_date,
                data            = excluded.data,
                photo_count     = excluded.photo_count,
                photos_archived = MAX(records.photos_archived, excluded.photos_archived),
                updated_at      = excluded.updated_at
            """,
            (vin, data.get('lot'), data.get('lot_id'), data.get('auction'),
             data.get('url'), data.get('status'), data.get('final_bid'),
             str(sale_date) if sale_date else None, payload, len(photos),
             photos_archived, now, now),
        )
        self._conn().commit()

    def touch_record(self, vin: str) -> None:
        """Bump updated_at without changing data (used after a refresh attempt
        confirmed there is nothing new, so we don't re-scrape on every hit)."""
        self._conn().execute(
            'UPDATE records SET updated_at = ? WHERE vin = ?',
            (_iso(utcnow()), vin),
        )
        self._conn().commit()

    def set_photos_archived(self, vin: str, count: int) -> None:
        self._conn().execute(
            'UPDATE records SET photos_archived = ? WHERE vin = ?', (count, vin)
        )
        self._conn().commit()

    # --- negative cache --------------------------------------------------------

    def get_negative(self, vin: str) -> Optional[Dict]:
        row = self._conn().execute(
            'SELECT * FROM negative_cache WHERE vin = ?', (vin,)
        ).fetchone()
        return dict(row) if row else None

    def set_negative(self, vin: str) -> None:
        self._conn().execute(
            """
            INSERT INTO negative_cache (vin, last_checked_at, check_count)
            VALUES (?, ?, 1)
            ON CONFLICT(vin) DO UPDATE SET
                last_checked_at = excluded.last_checked_at,
                check_count     = negative_cache.check_count + 1
            """,
            (vin, _iso(utcnow())),
        )
        self._conn().commit()

    def clear_negative(self, vin: str) -> None:
        self._conn().execute('DELETE FROM negative_cache WHERE vin = ?', (vin,))
        self._conn().commit()

    # --- stats -----------------------------------------------------------------

    def bump_stats(self, **fields: int) -> None:
        cols = [c for c in fields if c in _STAT_FIELDS and fields[c]]
        if not cols:
            return
        day = utcnow().strftime('%Y-%m-%d')
        assignments = ', '.join(f'{c} = {c} + ?' for c in cols)
        values = [fields[c] for c in cols]
        conn = self._conn()
        conn.execute('INSERT OR IGNORE INTO daily_stats (day) VALUES (?)', (day,))
        conn.execute(
            f'UPDATE daily_stats SET {assignments} WHERE day = ?',
            (*values, day),
        )
        conn.commit()

    def get_stats(self, days: int = 30) -> Dict:
        conn = self._conn()
        today = utcnow().strftime('%Y-%m-%d')
        today_row = conn.execute(
            'SELECT * FROM daily_stats WHERE day = ?', (today,)
        ).fetchone()
        window = conn.execute(
            """
            SELECT COALESCE(SUM(lookups), 0)        AS lookups,
                   COALESCE(SUM(cache_hits), 0)     AS cache_hits,
                   COALESCE(SUM(negative_hits), 0)  AS negative_hits,
                   COALESCE(SUM(scrapes), 0)        AS scrapes,
                   COALESCE(SUM(scrape_errors), 0)  AS scrape_errors,
                   COALESCE(SUM(found_live), 0)     AS found_live,
                   COALESCE(SUM(not_found_live), 0) AS not_found_live,
                   COALESCE(SUM(refreshes), 0)      AS refreshes
            FROM daily_stats
            WHERE day >= date('now', ?)
            """,
            (f'-{days} days',),
        ).fetchone()
        records = conn.execute('SELECT COUNT(*) AS c FROM records').fetchone()['c']
        negatives = conn.execute('SELECT COUNT(*) AS c FROM negative_cache').fetchone()['c']
        archived = conn.execute(
            'SELECT COUNT(*) AS c FROM records WHERE photos_archived > 0'
        ).fetchone()['c']
        by_auction = {
            row['auction'] or 'unknown': row['c']
            for row in conn.execute(
                'SELECT auction, COUNT(*) AS c FROM records GROUP BY auction'
            )
        }
        try:
            db_size = os.path.getsize(self.path)
        except OSError:
            db_size = 0
        return {
            'records_stored': records,
            'records_by_auction': by_auction,
            'records_with_archived_photos': archived,
            'negative_cache_entries': negatives,
            'db_size_bytes': db_size,
            'today': dict(today_row) if today_row else None,
            f'last_{days}_days': dict(window),
        }

    # --- maintenance -------------------------------------------------------------

    def all_vins(self) -> List[str]:
        return [r['vin'] for r in self._conn().execute('SELECT vin FROM records')]

    def close(self) -> None:
        conn = getattr(self._local, 'conn', None)
        if conn is not None:
            conn.close()
            self._local.conn = None
