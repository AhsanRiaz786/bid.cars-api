import os

from parser import BidCarsParser

FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'lot_page.html')


def _parse():
    with open(FIXTURE) as fh:
        html = fh.read()
    return BidCarsParser().parse(html, 43890783, '0')


def test_identity_fields():
    data = _parse()
    assert data is not None
    assert data['vin'] == '4JGDA5HB8HA881503'
    assert data['lot'] == '0-43890783'
    assert data['lot_id'] == 43890783
    assert data['auction'] == 'iaai'
    assert data['url'] == 'https://bid.cars/en/lot/0-43890783/2017-mercedes-benz-gle-350'


def test_vehicle_fields():
    data = _parse()
    assert data['title'] == '2017 Mercedes-Benz GLE 350'
    assert data['year'] == 2017
    assert data['make'] == 'Mercedes-Benz'
    assert data['model'] == 'GLE 350'
    assert data['series'] == '4MATIC'
    assert data['engine'] == '3.5L V6'
    assert data['cylinders'] == '6'
    assert data['transmission'] == 'Automatic'
    assert data['fuel_type'] == 'Gasoline'
    assert data['drive_line_type'] == 'AWD'
    assert data['body_style'] == 'SUV'
    assert data['exterior_color'] == 'Silver'
    assert data['interior_color'] == 'Black'


def test_condition_and_location():
    data = _parse()
    assert data['odometer'] == 32431
    assert data['loss'] == 'Collision'
    assert data['primary_damage'] == 'Front End'
    assert data['secondary_damage'] == 'Minor Dent/Scratches'
    assert data['keys_available'] is True
    assert data['condition'] == 'run_and_drives'
    assert data['location'] == 'Phoenix (AZ)'
    assert data['shipping_from'] == 'Phoenix Terminal'
    assert data['seller'] == 'State Farm Insurance'
    assert data['sale_document'] == 'Salvage Title (Arizona)'
    assert data['restraint_system'] == 'Dual Front Air Bags'


def test_sale_outcome():
    data = _parse()
    assert data['status'] == 'sold'
    assert data['final_bid'] == 13250.0
    assert data['actual_cash_value'] == 16610.0
    assert data['estimate_repair_cost'] == 4200.0
    assert str(data['sale_date']) == '2026-01-08'


def test_photos():
    data = _parse()
    assert 'https://pluto.bid.cars/photos/0-43890783/1.jpg' in data['photo_urls']
    assert 'https://pluto.bid.cars/photos/0-43890783/2.jpg' in data['photo_urls']
    assert 'https://mercury.bid.cars/thumbs/0-43890783/1.jpg' in data['photo_urls']
