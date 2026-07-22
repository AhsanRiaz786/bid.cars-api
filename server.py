#!/usr/bin/env python3
"""
Flask API for VIN-based auction data lookup.

Cache-first: every lookup is served from the local SQLite archive when
possible and only touches bid.cars for VINs we have never (or not recently)
seen. Once a record is captured it is stored permanently, so a VIN listed
today still resolves weeks or years later — even if the lot is removed
upstream.
"""
import logging
import re
from functools import wraps

from flask import Flask, jsonify, request, send_from_directory

import config
from photos import PhotoArchiver
from service import UpstreamError, get_service

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(threadName)s %(message)s'
)
logger = logging.getLogger(__name__)

app = Flask(__name__)

VIN_RE = re.compile(r'^[A-HJ-NPR-Z0-9]{17}$')


def require_api_key(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if config.API_KEY:
            supplied = request.headers.get('X-API-Key') or request.args.get('api_key')
            if supplied != config.API_KEY:
                return jsonify({'error': 'unauthorized',
                                'message': 'Missing or invalid API key'}), 401
        return fn(*args, **kwargs)
    return wrapper


def _clean_vin(raw: str):
    vin = (raw or '').strip().upper()
    if not VIN_RE.match(vin):
        return None
    return vin


_photo_reader = None


def _get_photo_reader() -> PhotoArchiver:
    """Listing/serving-only archiver (never downloads, so no thread pool)."""
    global _photo_reader
    if _photo_reader is None:
        _photo_reader = PhotoArchiver()
    return _photo_reader


def _archived_photos(vin: str):
    """Relative URLs of locally archived photos, if any."""
    if not config.ARCHIVE_PHOTOS:
        return []
    return [f'/api/photos/{vin}/{name}'
            for name in _get_photo_reader().list_archived(vin)]


def _found_response(outcome):
    vin = outcome['vin']
    data = outcome['data']
    return {
        'success': True,
        'vin': vin,
        'source': outcome['source'],
        'lookup_url': data.get('url'),
        'first_seen_at': outcome.get('first_seen_at'),
        'updated_at': outcome.get('updated_at'),
        'archived_photos': _archived_photos(vin),
        'data': data,
    }


@app.route('/health', methods=['GET'])
def health():
    return jsonify({'status': 'ok', 'service': 'VIN Lookup API', 'version': '2.0'})


@app.route('/api/lookup', methods=['GET'])
@require_api_key
def lookup():
    """
    Lookup auction data by VIN (cache-first).

    Query parameters:
        vin      Vehicle Identification Number (required)
        refresh  '1'/'true' to bypass caches and force a live scrape
    """
    vin = _clean_vin(request.args.get('vin', ''))
    if vin is None:
        return jsonify({
            'error': 'invalid_vin',
            'message': 'VIN must be 17 alphanumeric characters (no I, O, Q)'
        }), 400

    force = request.args.get('refresh', '').lower() in ('1', 'true', 'yes')

    try:
        outcome = get_service().resolve(vin, force_refresh=force)
    except UpstreamError as exc:
        return jsonify({
            'error': 'upstream_error',
            'message': f'bid.cars is currently unreachable and this VIN is not cached: {exc}',
            'vin': vin,
        }), 503

    if not outcome['found']:
        response = {
            'error': 'vin_not_found',
            'message': 'VIN not found in bid.cars database',
            'vin': vin,
            'source': outcome['source'],
        }
        if outcome.get('last_checked_at'):
            response['last_checked_at'] = outcome['last_checked_at']
        return jsonify(response), 404

    return jsonify(_found_response(outcome)), 200


@app.route('/api/batch', methods=['POST'])
@require_api_key
def batch_lookup():
    """
    Batch lookup. Body: {"vins": ["VIN1", ...], "refresh": false}
    Duplicates are resolved once; order of results matches input.
    """
    body = request.get_json(silent=True) or {}
    vins = body.get('vins')
    if not vins or not isinstance(vins, list):
        return jsonify({'error': 'invalid_request',
                        'message': 'Request must contain "vins" array'}), 400
    if len(vins) > config.BATCH_MAX:
        return jsonify({'error': 'too_many_vins',
                        'message': f'Maximum {config.BATCH_MAX} VINs per batch request'}), 400

    force = bool(body.get('refresh'))

    cleaned = []
    invalid = {}
    for raw in vins:
        vin = _clean_vin(str(raw))
        if vin is None:
            invalid[str(raw)] = {
                'vin': str(raw).strip().upper(),
                'error': 'invalid_vin',
                'message': 'Invalid VIN format',
            }
        else:
            cleaned.append(vin)

    outcomes = {o['vin']: o for o in get_service().resolve_many(cleaned, force_refresh=force)}

    results = []
    for raw in vins:
        key = str(raw).strip().upper()
        if str(raw) in invalid:
            results.append(invalid[str(raw)])
            continue
        outcome = outcomes[key]
        if outcome.get('error'):
            results.append({'vin': key, 'error': outcome['error'],
                            'message': outcome.get('message', ''),
                            'source': outcome['source']})
        elif not outcome['found']:
            results.append({'vin': key, 'error': 'not_found',
                            'message': 'VIN not found', 'source': outcome['source']})
        else:
            entry = _found_response(outcome)
            entry['url'] = entry.pop('lookup_url')
            results.append(entry)

    return jsonify({
        'total': len(vins),
        'successful': sum(1 for r in results if r.get('success')),
        'failed': sum(1 for r in results if not r.get('success')),
        'results': results,
    }), 200


@app.route('/api/records/<vin>', methods=['GET'])
@require_api_key
def get_record(vin):
    """Read a record straight from the local archive — never scrapes."""
    vin = _clean_vin(vin)
    if vin is None:
        return jsonify({'error': 'invalid_vin',
                        'message': 'VIN must be 17 alphanumeric characters'}), 400
    record = get_service().db.get_record(vin)
    if not record:
        return jsonify({'error': 'not_in_archive',
                        'message': 'VIN has never been captured into the local archive',
                        'vin': vin}), 404
    return jsonify({
        'success': True,
        'vin': vin,
        'source': 'archive',
        'first_seen_at': record['first_seen_at'],
        'updated_at': record['updated_at'],
        'archived_photos': _archived_photos(vin),
        'data': record['data'],
    }), 200


@app.route('/api/photos/<vin>', methods=['GET'])
@require_api_key
def list_photos(vin):
    vin = _clean_vin(vin)
    if vin is None:
        return jsonify({'error': 'invalid_vin'}), 400
    record = get_service().db.get_record(vin)
    return jsonify({
        'vin': vin,
        'photo_urls': (record['data'].get('photo_urls') if record else []) or [],
        'archived_photos': _archived_photos(vin),
    }), 200


@app.route('/api/photos/<vin>/<path:filename>', methods=['GET'])
@require_api_key
def serve_photo(vin, filename):
    vin = _clean_vin(vin)
    if vin is None:
        return jsonify({'error': 'invalid_vin'}), 400
    return send_from_directory(_get_photo_reader().vin_dir(vin), filename)


@app.route('/api/stats', methods=['GET'])
@require_api_key
def stats():
    """Usage and savings counters — how much work the cache is absorbing."""
    payload = get_service().db.get_stats()
    window = payload.get('last_30_days') or {}
    saved = (window.get('cache_hits') or 0) + (window.get('negative_hits') or 0)
    payload['upstream_requests_saved_last_30_days'] = saved
    payload['config'] = {
        'negative_ttl_hours': config.NEGATIVE_TTL_HOURS,
        'refresh_pending_hours': config.REFRESH_PENDING_HOURS,
        'refresh_not_sold_hours': config.REFRESH_NOT_SOLD_HOURS,
        'min_request_interval': config.MIN_REQUEST_INTERVAL,
        'archive_photos': config.ARCHIVE_PHOTOS,
        'batch_max': config.BATCH_MAX,
    }
    return jsonify(payload), 200


@app.errorhandler(404)
def not_found(e):
    return jsonify({
        'error': 'not_found',
        'message': 'Endpoint not found',
        'available_endpoints': {
            'GET /health': 'Health check',
            'GET /api/lookup?vin=VIN': 'Lookup single VIN (cache-first)',
            'POST /api/batch': 'Batch lookup multiple VINs',
            'GET /api/records/VIN': 'Read from local archive only (no scrape)',
            'GET /api/photos/VIN': 'List photo URLs and archived files',
            'GET /api/stats': 'Usage, cache hit rate, archive size',
        }
    }), 404


@app.errorhandler(500)
def server_error(e):
    return jsonify({'error': 'server_error', 'message': 'Internal server error'}), 500


if __name__ == '__main__':
    logger.info('VIN Lookup API starting on port %d (auth %s, photo archive %s)',
                config.PORT, 'ON' if config.API_KEY else 'OFF — set API_KEY in production',
                'ON' if config.ARCHIVE_PHOTOS else 'OFF')
    app.run(host='0.0.0.0', port=config.PORT, debug=False, threaded=True)
