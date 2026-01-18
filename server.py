#!/usr/bin/env python3
"""
Flask API for VIN-based auction data lookup
No proxies, no database - just direct scraping on demand
"""
from flask import Flask, request, jsonify
from curl_cffi.requests import Session
import re
import logging
from typing import Optional, Dict
from parser import BidCarsParser

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s'
)
logger = logging.getLogger(__name__)

app = Flask(__name__)

# Initialize parser
parser = BidCarsParser()

# User agent for requests
USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'


def lookup_vin(vin: str) -> Optional[Dict]:
    """
    Lookup VIN using bid.cars API
    Returns: {"results": 1, "url": "https://bid.cars/en/lot/0-43890783/..."}
    """
    try:
        api_url = f"https://bid.cars/app/search/en/vin-lot/{vin}/false"
        
        logger.info(f"Looking up VIN: {vin}")
        logger.info(f"API URL: {api_url}")
        
        with Session(impersonate="chrome120") as session:
            response = session.get(
                api_url,
                headers={'User-Agent': USER_AGENT},
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                logger.info(f"API Response: {data}")
                return data
            else:
                logger.error(f"API returned status {response.status_code}")
                return None
                
    except Exception as e:
        logger.error(f"VIN lookup failed: {type(e).__name__}: {str(e)}")
        return None


def extract_lot_info(url: str) -> Optional[tuple]:
    """
    Extract prefix and lot_id from URL
    Example: https://bid.cars/en/lot/0-43890783/... -> ('0', 43890783)
    """
    try:
        match = re.search(r'/lot/(\d)-(\d+)', url)
        if match:
            prefix = match.group(1)
            lot_id = int(match.group(2))
            return (prefix, lot_id)
        return None
    except Exception as e:
        logger.error(f"Error extracting lot info: {e}")
        return None


def scrape_lot(url: str, prefix: str, lot_id: int) -> Optional[Dict]:
    """
    Scrape the lot page and parse it
    """
    try:
        logger.info(f"Scraping: {url}")
        
        with Session(impersonate="chrome120") as session:
            response = session.get(
                url,
                headers={
                    'User-Agent': USER_AGENT,
                    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                    'Accept-Language': 'en-US,en;q=0.9',
                },
                timeout=15
            )
            
            if response.status_code == 200:
                logger.info(f"Got HTML ({len(response.text)} bytes)")
                
                # Parse using your existing parser
                data = parser.parse(response.text, lot_id, prefix)
                
                if data:
                    logger.info(f"Parsed successfully: {data.get('year')} {data.get('make')} {data.get('model')}")
                    
                    # Convert datetime objects to strings for JSON
                    if data.get('parsed_date'):
                        data['parsed_date'] = str(data['parsed_date'])
                    if data.get('sale_date'):
                        data['sale_date'] = str(data['sale_date'])
                    if data.get('auction_date'):
                        data['auction_date'] = str(data['auction_date'])
                    
                    return data
                else:
                    logger.warning("Parser returned no data")
                    return None
                    
            elif response.status_code == 410:
                logger.warning("Lot archived (410)")
                return {'error': 'archived', 'message': 'This lot has been archived'}
            elif response.status_code == 404:
                logger.warning("Lot not found (404)")
                return {'error': 'not_found', 'message': 'Lot not found'}
            else:
                logger.error(f"HTTP {response.status_code}")
                return {'error': 'http_error', 'status_code': response.status_code}
                
    except Exception as e:
        logger.error(f"Scraping failed: {type(e).__name__}: {str(e)}")
        return {'error': 'scrape_failed', 'message': str(e)}


@app.route('/health', methods=['GET'])
def health():
    """Health check endpoint"""
    return jsonify({
        'status': 'ok',
        'service': 'VIN Lookup API',
        'version': '1.0'
    })


@app.route('/api/lookup', methods=['GET'])
def lookup():
    """
    Lookup auction data by VIN
    
    Query Parameters:
        vin: Vehicle Identification Number (required)
        
    Returns:
        JSON with auction data or error
        
    Example:
        GET /api/lookup?vin=4JGDA5HB8HA881503
    """
    # Get VIN from query params
    vin = request.args.get('vin', '').strip().upper()
    
    if not vin:
        return jsonify({
            'error': 'missing_vin',
            'message': 'VIN parameter is required'
        }), 400
    
    # Validate VIN format (17 characters, alphanumeric)
    if not re.match(r'^[A-HJ-NPR-Z0-9]{17}$', vin):
        return jsonify({
            'error': 'invalid_vin',
            'message': 'VIN must be 17 alphanumeric characters (no I, O, Q)'
        }), 400
    
    logger.info(f"=== NEW REQUEST: VIN {vin} ===")
    
    # Step 1: Lookup VIN in bid.cars API
    lookup_result = lookup_vin(vin)
    
    if not lookup_result:
        return jsonify({
            'error': 'lookup_failed',
            'message': 'Failed to lookup VIN in bid.cars database',
            'vin': vin
        }), 500
    
    # Check if VIN was found
    if lookup_result.get('results', 0) == 0:
        return jsonify({
            'error': 'vin_not_found',
            'message': 'VIN not found in bid.cars database',
            'vin': vin
        }), 404
    
    # Step 2: Extract lot info from URL
    lot_url = lookup_result.get('url')
    if not lot_url:
        return jsonify({
            'error': 'no_url',
            'message': 'No URL returned from lookup',
            'vin': vin
        }), 500
    
    lot_info = extract_lot_info(lot_url)
    if not lot_info:
        return jsonify({
            'error': 'invalid_url',
            'message': 'Could not extract lot information from URL',
            'url': lot_url
        }), 500
    
    prefix, lot_id = lot_info
    logger.info(f"Found lot: {prefix}-{lot_id}")
    
    # Step 3: Scrape and parse the lot page
    data = scrape_lot(lot_url, prefix, lot_id)
    
    if not data:
        return jsonify({
            'error': 'scrape_failed',
            'message': 'Failed to scrape lot data',
            'vin': vin,
            'url': lot_url
        }), 500
    
    # Check if data contains an error
    if 'error' in data:
        return jsonify({
            **data,
            'vin': vin,
            'url': lot_url
        }), 500
    
    # Step 4: Return success with full data
    logger.info(f"=== SUCCESS: {vin} ===")
    
    return jsonify({
        'success': True,
        'vin': vin,
        'lookup_url': lot_url,
        'data': data
    }), 200


@app.route('/api/batch', methods=['POST'])
def batch_lookup():
    """
    Batch lookup multiple VINs
    
    Request Body:
        {
            "vins": ["VIN1", "VIN2", ...]
        }
        
    Returns:
        JSON array with results for each VIN
    """
    try:
        body = request.get_json()
        vins = body.get('vins', [])
        
        if not vins or not isinstance(vins, list):
            return jsonify({
                'error': 'invalid_request',
                'message': 'Request must contain "vins" array'
            }), 400
        
        if len(vins) > 100:
            return jsonify({
                'error': 'too_many_vins',
                'message': 'Maximum 100 VINs per batch request'
            }), 400
        
        results = []
        
        for vin in vins:
            vin = vin.strip().upper()
            
            # Validate VIN
            if not re.match(r'^[A-HJ-NPR-Z0-9]{17}$', vin):
                results.append({
                    'vin': vin,
                    'error': 'invalid_vin',
                    'message': 'Invalid VIN format'
                })
                continue
            
            logger.info(f"Processing batch VIN: {vin}")
            
            # Lookup
            lookup_result = lookup_vin(vin)
            if not lookup_result or lookup_result.get('results', 0) == 0:
                results.append({
                    'vin': vin,
                    'error': 'not_found',
                    'message': 'VIN not found'
                })
                continue
            
            # Extract lot info
            lot_url = lookup_result.get('url')
            lot_info = extract_lot_info(lot_url)
            if not lot_info:
                results.append({
                    'vin': vin,
                    'error': 'invalid_url',
                    'message': 'Could not parse lot URL'
                })
                continue
            
            prefix, lot_id = lot_info
            
            # Scrape
            data = scrape_lot(lot_url, prefix, lot_id)
            if not data or 'error' in data:
                results.append({
                    'vin': vin,
                    'error': 'scrape_failed',
                    'message': 'Failed to scrape lot data',
                    'url': lot_url
                })
                continue
            
            # Success
            results.append({
                'vin': vin,
                'success': True,
                'url': lot_url,
                'data': data
            })
        
        return jsonify({
            'total': len(vins),
            'successful': sum(1 for r in results if r.get('success')),
            'failed': sum(1 for r in results if not r.get('success')),
            'results': results
        }), 200
        
    except Exception as e:
        logger.error(f"Batch lookup error: {e}")
        return jsonify({
            'error': 'server_error',
            'message': str(e)
        }), 500


@app.errorhandler(404)
def not_found(e):
    return jsonify({
        'error': 'not_found',
        'message': 'Endpoint not found',
        'available_endpoints': {
            'GET /health': 'Health check',
            'GET /api/lookup?vin=VIN': 'Lookup single VIN',
            'POST /api/batch': 'Batch lookup multiple VINs'
        }
    }), 404


@app.errorhandler(500)
def server_error(e):
    return jsonify({
        'error': 'server_error',
        'message': 'Internal server error'
    }), 500


if __name__ == '__main__':
    logger.info("=" * 80)
    logger.info("🚀 VIN Lookup API Starting")
    logger.info("=" * 80)
    logger.info("Endpoints:")
    logger.info("  GET  /health              - Health check")
    logger.info("  GET  /api/lookup?vin=VIN  - Lookup single VIN")
    logger.info("  POST /api/batch           - Batch lookup")
    logger.info("=" * 80)
    
    # Run Flask app
    app.run(
        host='0.0.0.0',
        port=8000,
        debug=True
    )