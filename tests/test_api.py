import json

import pytest

import config
import server
from tests.helpers import SCRAPE_FAIL, VIN_A, VIN_B, VIN_C, make_record


@pytest.fixture
def client(vin_service, monkeypatch):
    monkeypatch.setattr(server, 'get_service', lambda: vin_service)
    server.app.config['TESTING'] = True
    with server.app.test_client() as test_client:
        yield test_client


def test_health(client):
    response = client.get('/health')
    assert response.status_code == 200
    assert response.get_json()['status'] == 'ok'


def test_lookup_invalid_vin(client):
    response = client.get('/api/lookup?vin=NOT_A_VIN')
    assert response.status_code == 400
    assert response.get_json()['error'] == 'invalid_vin'


def test_lookup_found(client, fake_scraper):
    fake_scraper.responses[VIN_A] = make_record(VIN_A)
    response = client.get(f'/api/lookup?vin={VIN_A.lower()}')  # case-insensitive
    assert response.status_code == 200
    body = response.get_json()
    assert body['success'] is True
    assert body['vin'] == VIN_A
    assert body['source'] == 'live'
    assert body['data']['make'] == 'Mercedes-Benz'
    assert body['lookup_url'].startswith('https://bid.cars/en/lot/')

    again = client.get(f'/api/lookup?vin={VIN_A}').get_json()
    assert again['source'] == 'cache'


def test_lookup_not_found(client):
    response = client.get(f'/api/lookup?vin={VIN_B}')
    assert response.status_code == 404
    body = response.get_json()
    assert body['error'] == 'vin_not_found'
    assert body['source'] == 'live'


def test_lookup_upstream_error(client, fake_scraper):
    fake_scraper.responses[VIN_C] = SCRAPE_FAIL
    response = client.get(f'/api/lookup?vin={VIN_C}')
    assert response.status_code == 503
    assert response.get_json()['error'] == 'upstream_error'


def test_api_key_enforced(client, monkeypatch):
    monkeypatch.setattr(config, 'API_KEY', 'secret123')
    denied = client.get(f'/api/lookup?vin={VIN_A}')
    assert denied.status_code == 401

    allowed = client.get(f'/api/lookup?vin={VIN_B}',
                         headers={'X-API-Key': 'secret123'})
    assert allowed.status_code in (200, 404)  # authorized (VIN_B not found)

    health = client.get('/health')
    assert health.status_code == 200  # health stays open for monitoring


def test_batch(client, fake_scraper):
    fake_scraper.responses[VIN_A] = make_record(VIN_A)
    response = client.post(
        '/api/batch',
        data=json.dumps({'vins': [VIN_A, VIN_B, 'garbage']}),
        content_type='application/json',
    )
    assert response.status_code == 200
    body = response.get_json()
    assert body['total'] == 3
    assert body['successful'] == 1
    assert body['failed'] == 2
    by_vin = {r['vin']: r for r in body['results']}
    assert by_vin[VIN_A]['success'] is True
    assert by_vin[VIN_A]['url'].startswith('https://bid.cars/')
    assert by_vin[VIN_B]['error'] == 'not_found'
    assert by_vin['GARBAGE']['error'] == 'invalid_vin'


def test_batch_limit(client):
    response = client.post(
        '/api/batch',
        data=json.dumps({'vins': [VIN_A] * (config.BATCH_MAX + 1)}),
        content_type='application/json',
    )
    assert response.status_code == 400
    assert response.get_json()['error'] == 'too_many_vins'


def test_records_endpoint_reads_archive_only(client, fake_scraper):
    absent = client.get(f'/api/records/{VIN_A}')
    assert absent.status_code == 404

    fake_scraper.responses[VIN_A] = make_record(VIN_A)
    client.get(f'/api/lookup?vin={VIN_A}')

    calls_before = len(fake_scraper.calls)
    archived = client.get(f'/api/records/{VIN_A}')
    assert archived.status_code == 200
    assert archived.get_json()['source'] == 'archive'
    assert len(fake_scraper.calls) == calls_before  # never scrapes


def test_stats_endpoint(client, fake_scraper):
    fake_scraper.responses[VIN_A] = make_record(VIN_A)
    client.get(f'/api/lookup?vin={VIN_A}')
    client.get(f'/api/lookup?vin={VIN_A}')

    response = client.get('/api/stats')
    assert response.status_code == 200
    body = response.get_json()
    assert body['records_stored'] == 1
    assert body['today']['lookups'] == 2
    assert body['today']['cache_hits'] == 1
    assert 'upstream_requests_saved_last_30_days' in body
    assert body['config']['negative_ttl_hours'] == config.NEGATIVE_TTL_HOURS
