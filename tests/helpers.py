"""Shared test doubles and helpers (single import point — do not duplicate
these in conftest.py, or sentinels lose identity across module instances)."""
import threading
from datetime import timedelta

from db import utcnow
from scraper import NOT_FOUND, ScrapeError

VIN_A = '4JGDA5HB8HA881503'
VIN_B = '1FTFW1ET5DFC10312'
VIN_C = '5YJ3E1EA7KF317000'

SCRAPE_FAIL = object()


def make_record(vin=VIN_A, status='sold', final_bid=13250.0, **overrides):
    """A normalized record like scraper.lookup() would return."""
    record = {
        'url': f'https://bid.cars/en/lot/0-43890783/{vin.lower()}',
        'lot': '0-43890783',
        'lot_id': 43890783,
        'auction': 'iaai',
        'parsed_date': '2026-07-22T00:00:00',
        'title': '2017 Mercedes-Benz GLE 350',
        'vin': vin,
        'sale_date': '2026-01-08',
        'auction_date': '2026-01-08',
        'year': 2017,
        'make': 'Mercedes-Benz',
        'model': 'GLE 350',
        'status': status,
        'final_bid': final_bid,
        'odometer': 32431,
        'primary_damage': 'Front End',
        'photo_urls': [
            'https://pluto.bid.cars/photos/0-43890783/1.jpg',
            'https://pluto.bid.cars/photos/0-43890783/2.jpg',
        ],
    }
    record.update(overrides)
    return record


class FakeScraper:
    """Programmable stand-in for BidCarsScraper — no network."""

    def __init__(self):
        self.responses = {}
        self.calls = []
        self._lock = threading.Lock()

    def lookup(self, vin):
        with self._lock:
            self.calls.append(vin)
        result = self.responses.get(vin, NOT_FOUND)
        if result is SCRAPE_FAIL:
            raise ScrapeError('simulated upstream failure')
        return result


def backdate_record(db, vin, hours):
    ts = (utcnow() - timedelta(hours=hours)).strftime('%Y-%m-%dT%H:%M:%SZ')
    conn = db._conn()
    conn.execute('UPDATE records SET updated_at = ? WHERE vin = ?', (ts, vin))
    conn.commit()


def backdate_negative(db, vin, hours):
    ts = (utcnow() - timedelta(hours=hours)).strftime('%Y-%m-%dT%H:%M:%SZ')
    conn = db._conn()
    conn.execute('UPDATE negative_cache SET last_checked_at = ? WHERE vin = ?', (ts, vin))
    conn.commit()
