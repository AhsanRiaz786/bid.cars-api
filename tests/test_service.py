import pytest

import config
from service import UpstreamError
from tests.helpers import (
    SCRAPE_FAIL, VIN_A, VIN_B, VIN_C,
    backdate_negative, backdate_record, make_record,
)


def test_live_lookup_then_cache_hit(vin_service, fake_scraper):
    fake_scraper.responses[VIN_A] = make_record(VIN_A)

    first = vin_service.resolve(VIN_A)
    assert first['found'] is True
    assert first['source'] == 'live'
    assert first['data']['final_bid'] == 13250.0
    assert len(fake_scraper.calls) == 1

    second = vin_service.resolve(VIN_A)
    assert second['source'] == 'cache'
    assert second['data']['vin'] == VIN_A
    assert len(fake_scraper.calls) == 1  # no second upstream hit


def test_not_found_uses_negative_cache(vin_service, fake_scraper, database):
    result = vin_service.resolve(VIN_B)
    assert result['found'] is False
    assert result['source'] == 'live'
    assert len(fake_scraper.calls) == 1

    again = vin_service.resolve(VIN_B)
    assert again['found'] is False
    assert again['source'] == 'negative_cache'
    assert len(fake_scraper.calls) == 1

    # after the TTL expires the VIN is re-checked — and can now be found
    backdate_negative(database, VIN_B, config.NEGATIVE_TTL_HOURS + 1)
    fake_scraper.responses[VIN_B] = make_record(VIN_B)
    found = vin_service.resolve(VIN_B)
    assert found['found'] is True
    assert found['source'] == 'live'
    assert len(fake_scraper.calls) == 2
    assert database.get_negative(VIN_B) is None  # cleared on success


def test_sold_records_are_final(vin_service, fake_scraper, database):
    fake_scraper.responses[VIN_A] = make_record(VIN_A, status='sold')
    vin_service.resolve(VIN_A)
    backdate_record(database, VIN_A, hours=24 * 365)  # a year old

    result = vin_service.resolve(VIN_A)
    assert result['source'] == 'cache'
    assert len(fake_scraper.calls) == 1  # sold => never re-scraped


def test_pending_record_refreshes_and_converges_to_sold(vin_service, fake_scraper, database):
    fake_scraper.responses[VIN_A] = make_record(VIN_A, status='active', final_bid=None)
    vin_service.resolve(VIN_A)
    backdate_record(database, VIN_A, hours=config.REFRESH_PENDING_HOURS + 1)

    fake_scraper.responses[VIN_A] = make_record(VIN_A, status='sold', final_bid=14100.0)
    refreshed = vin_service.resolve(VIN_A)
    assert refreshed['source'] == 'refreshed'
    assert refreshed['data']['status'] == 'sold'
    assert refreshed['data']['final_bid'] == 14100.0
    assert len(fake_scraper.calls) == 2

    # now final — no more upstream traffic even when old again
    backdate_record(database, VIN_A, hours=24 * 90)
    assert vin_service.resolve(VIN_A)['source'] == 'cache'
    assert len(fake_scraper.calls) == 2


def test_refresh_failure_serves_stale_copy(vin_service, fake_scraper, database):
    fake_scraper.responses[VIN_A] = make_record(VIN_A, status='active')
    vin_service.resolve(VIN_A)
    backdate_record(database, VIN_A, hours=config.REFRESH_PENDING_HOURS + 1)

    fake_scraper.responses[VIN_A] = SCRAPE_FAIL
    result = vin_service.resolve(VIN_A)
    assert result['found'] is True
    assert result['source'] == 'cache_stale'
    assert result['data']['vin'] == VIN_A


def test_upstream_gone_keeps_archived_record(vin_service, fake_scraper, database):
    """Lot removed from bid.cars → our archive copy still serves (the point!)."""
    fake_scraper.responses[VIN_A] = make_record(VIN_A, status='active')
    vin_service.resolve(VIN_A)
    backdate_record(database, VIN_A, hours=config.REFRESH_PENDING_HOURS + 1)

    del fake_scraper.responses[VIN_A]  # scraper now says NOT_FOUND
    result = vin_service.resolve(VIN_A)
    assert result['found'] is True
    assert result['source'] == 'cache'
    assert database.get_record(VIN_A) is not None

    # updated_at was bumped, so the very next hit is a plain cache hit
    calls_before = len(fake_scraper.calls)
    assert vin_service.resolve(VIN_A)['source'] == 'cache'
    assert len(fake_scraper.calls) == calls_before


def test_force_refresh_bypasses_cache(vin_service, fake_scraper):
    fake_scraper.responses[VIN_A] = make_record(VIN_A, status='sold')
    vin_service.resolve(VIN_A)
    fake_scraper.responses[VIN_A] = make_record(VIN_A, status='sold', final_bid=99999.0)

    result = vin_service.resolve(VIN_A, force_refresh=True)
    assert result['source'] == 'refreshed'
    assert result['data']['final_bid'] == 99999.0
    assert len(fake_scraper.calls) == 2


def test_upstream_error_with_no_cache_raises(vin_service, fake_scraper):
    fake_scraper.responses[VIN_C] = SCRAPE_FAIL
    with pytest.raises(UpstreamError):
        vin_service.resolve(VIN_C)


def test_batch_dedupes_and_preserves_order(vin_service, fake_scraper):
    fake_scraper.responses[VIN_A] = make_record(VIN_A)
    fake_scraper.responses[VIN_C] = SCRAPE_FAIL

    results = vin_service.resolve_many([VIN_A, VIN_B, VIN_A, VIN_C])
    assert [r['vin'] for r in results] == [VIN_A, VIN_B, VIN_A, VIN_C]
    assert results[0]['found'] and results[2]['found']
    assert results[1]['found'] is False
    assert results[3]['source'] == 'error'
    assert results[3]['error'] == 'upstream_error'
    # duplicate VIN_A resolved once
    assert fake_scraper.calls.count(VIN_A) == 1


def test_stats_counters(vin_service, fake_scraper, database):
    fake_scraper.responses[VIN_A] = make_record(VIN_A)
    vin_service.resolve(VIN_A)   # live
    vin_service.resolve(VIN_A)   # cache
    vin_service.resolve(VIN_B)   # not found live
    vin_service.resolve(VIN_B)   # negative cache

    stats = database.get_stats()
    today = stats['today']
    assert today['lookups'] == 4
    assert today['cache_hits'] == 1
    assert today['negative_hits'] == 1
    assert today['scrapes'] == 2
    assert today['found_live'] == 1
    assert today['not_found_live'] == 1
    assert stats['records_stored'] == 1
    assert stats['negative_cache_entries'] == 1
