#!/usr/bin/env python3
"""
HTML Parser for bid.cars lot pages
Extracts all fields defined in details.json
"""
import re
from typing import Dict, List, Optional
from bs4 import BeautifulSoup
from datetime import datetime
import logging

logger = logging.getLogger(__name__)


class BidCarsParser:
    """Parser for bid.cars lot pages"""
    
    def parse(self, html: str, lot_id: int, auction_prefix: str) -> Optional[Dict]:
        """
        Parse HTML and extract all data fields
        Returns dict matching details.json structure
        """
        try:
            soup = BeautifulSoup(html, 'lxml')
            
            # Determine auction type
            auction = 'iaai' if auction_prefix == '0' else 'copart'
            
            # Extract data
            data = {
                'url': self._extract_url(soup, lot_id, auction_prefix),
                'lot': f"{auction_prefix}-{lot_id}",
                'lot_id': lot_id,
                'auction': auction,
                'parsed_date': datetime.utcnow(),  # PostgreSQL expects datetime object, not string
                
                # Title and VIN
                'title': self._extract_title(soup),
                'vin': self._extract_vin(soup),
                
                # Dates
                'sale_date': self._extract_sale_date(soup),
                'auction_date': self._extract_auction_date(soup),
                
                # Vehicle Info
                'year': self._extract_year(soup),
                'make': self._extract_make(soup),
                'model': self._extract_model(soup),
                'series': self._extract_series(soup),
                'exterior_color': self._extract_exterior_color(soup),
                'interior_color': self._extract_interior_color(soup),
                'transmission': self._extract_transmission(soup),
                'fuel_type': self._extract_fuel_type(soup),
                'engine': self._extract_engine(soup),
                'cylinders': self._extract_cylinders(soup),
                'drive_line_type': self._extract_drive_line_type(soup),
                'body_style': self._extract_body_style(soup),
                
                # Location
                'location': self._extract_location(soup),
                'shipping_from': self._extract_shipping_from(soup),
                
                # Seller & Document
                'seller': self._extract_seller(soup),
                'sale_document': self._extract_sale_document(soup),
                
                # Condition
                'status': self._extract_status(soup),
                'odometer': self._extract_odometer(soup),
                'loss': self._extract_loss(soup),
                'primary_damage': self._extract_primary_damage(soup),
                'secondary_damage': self._extract_secondary_damage(soup),
                'keys_available': self._extract_keys_available(soup),
                'condition': self._extract_condition(soup),
                
                # Financial
                'final_bid': self._extract_final_bid(soup),
                'actual_cash_value': self._extract_acv(soup),
                'estimate_repair_cost': self._extract_erc(soup),
                
                # Other
                'restraint_system': self._extract_restraint_system(soup),
                
                # Photos
                'photo_urls': self.extract_photos(html, auction_prefix, lot_id),
            }
            
            return data
            
        except Exception as e:
            logger.error(f"Error parsing lot {auction_prefix}-{lot_id}: {e}")
            return None
    
    def extract_photos(self, html: str, auction_prefix: str, lot_id: int) -> List[str]:
        """Extract all photo URLs"""
        photos = []
        try:
            soup = BeautifulSoup(html, 'lxml')
            
            # Pattern 1: f-carousel__slide with data-src
            for slide in soup.find_all('div', class_='f-carousel__slide'):
                data_src = slide.get('data-src')
                if data_src and 'pluto.bid.car' in data_src:
                    photos.append(data_src)
            
            # Pattern 2: img tags with mercury.bid.cars
            for img in soup.find_all('img'):
                src = img.get('src', '')
                if 'mercury.bid.cars' in src or 'pluto.bid.car' in src:
                    # Convert mercury to pluto for full resolution
                    
                    if src not in photos:
                        photos.append(src)
            
            # Deduplicate and sort
            photos = sorted(list(set(photos)))
            
        except Exception as e:
            logger.error(f"Error extracting photos: {e}")
        
        return photos
    
    def _extract_text(self, soup: BeautifulSoup, selectors: List[tuple]) -> Optional[str]:
        """Helper to extract text using multiple selector strategies"""
        for selector_type, selector, attribute in selectors:
            try:
                if selector_type == 'class':
                    elem = soup.find(class_=selector)
                elif selector_type == 'tag':
                    elem = soup.find(selector)
                elif selector_type == 'text':
                    elem = soup.find(text=re.compile(selector, re.IGNORECASE))
                    if elem and elem.parent:
                        elem = elem.parent
                else:
                    continue
                
                if elem:
                    if attribute:
                        return elem.get(attribute, '').strip()
                    else:
                        return elem.get_text(strip=True)
            except:
                continue
        return None
    
    def _extract_url(self, soup: BeautifulSoup, lot_id: int, auction_prefix: str) -> str:
        """Extract URL"""
        # Try to get from meta tags
        og_url = soup.find('meta', property='og:url')
        if og_url and og_url.get('content'):
            return og_url['content']
        
        # Construct from lot ID
        return f"https://bid.cars/en/lot/{auction_prefix}-{lot_id}"
    
    def _extract_title(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract title"""
        title_elem = soup.find('h2', class_='title_lot')
        if title_elem:
            return title_elem.get_text(strip=True)
        
        # Fallback to meta title
        meta_title = soup.find('meta', property='og:title')
        if meta_title:
            title = meta_title.get('content', '')
            # Remove " | Bid History | BidCars"
            return re.sub(r'\s*\|\s*.*$', '', title)
        
        return None
    
    def _extract_vin(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract VIN"""
        # Method 1: Find h1 with class copy-vin
        vin_elem = soup.find('h1', class_='vin_lot copy-vin')
        if vin_elem:
            return vin_elem.get_text(strip=True)
        
        # Method 2: Find span with class vin-drop
        vin_span = soup.find('span', class_='vin-drop')
        if vin_span:
            return vin_span.get_text(strip=True)
        
        return None
    
    def _extract_sale_date(self, soup: BeautifulSoup):
        """Extract sale/auction date - returns datetime.date object or None"""
        # Look for "Auction date" section
        date_section = soup.find('div', class_='time-frame')
        if date_section:
            date_text = date_section.get_text()
            # Extract date like "Thursday, January 8, 2026"
            date_match = re.search(r'(\w+,\s+\w+\s+\d+,\s+\d{4})', date_text)
            if date_match:
                try:
                    date_str = date_match.group(1)
                    date_obj = datetime.strptime(date_str, '%A, %B %d, %Y')
                    return date_obj.date()  # Return date object, not string
                except:
                    pass
        
        # Fallback: Check sales history table
        sales_table = soup.find('table', class_='sales-history-table')
        if sales_table:
            rows = sales_table.find_all('tr')
            if len(rows) > 1:  # Skip header
                last_row = rows[-1]
                date_cell = last_row.find_all('td')
                if date_cell and len(date_cell) > 0:
                    try:
                        date_text = date_cell[0].get_text(strip=True)
                        # Format: YYYY-MM-DD
                        if date_text and re.match(r'\d{4}-\d{2}-\d{2}', date_text):
                            return datetime.strptime(date_text, '%Y-%m-%d').date()
                    except (IndexError, AttributeError, ValueError):
                        pass
        
        return None
    
    def _extract_auction_date(self, soup: BeautifulSoup):
        """Extract auction date (same as sale_date for now) - returns datetime.date object or None"""
        return self._extract_sale_date(soup)
    
    def _extract_year(self, soup: BeautifulSoup) -> Optional[int]:
        """Extract year"""
        title = self._extract_title(soup)
        if title:
            # Extract year from title like "2019 Ford Escape, SE"
            year_match = re.search(r'(19|20)\d{2}', title)
            if year_match:
                try:
                    return int(year_match.group(0))
                except:
                    pass
        return None
    
    def _extract_make(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract make"""
        title = self._extract_title(soup)
        if title:
            try:
                # Extract from "2019 Ford Escape, SE"
                parts = title.split()
                if parts and len(parts) >= 2:
                    return parts[1]  # "Ford"
            except (IndexError, AttributeError):
                pass
        return None
    
    def _extract_model(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract model"""
        # Look for Model in options list
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Model' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    return span.get_text(strip=True)
        
        # Fallback: from title
        title = self._extract_title(soup)
        if title:
            try:
                # Extract from "2019 Ford Escape, SE"
                parts = title.split(',')[0].split()  # "2019 Ford Escape"
                if len(parts) >= 3:
                    return parts[2]  # "Escape"
            except (IndexError, AttributeError):
                pass
        
        return None
    
    def _extract_series(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract series/trim"""
        # Look for Series in options list
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Series' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    return span.get_text(strip=True)
        
        # Fallback: from title after comma
        title = self._extract_title(soup)
        if title and ',' in title:
            try:
                parts = title.split(',')
                if parts and len(parts) >= 2:
                    return parts[-1].strip()  # "SE"
            except (IndexError, AttributeError):
                pass
        
        return None
    
    def _extract_exterior_color(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract exterior color"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Exterior color' in text or 'Exterior' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    return span.get_text(strip=True)
        return None
    
    def _extract_interior_color(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract interior color"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Interior' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    return span.get_text(strip=True)
        return None
    
    def _extract_transmission(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract transmission"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Transmission' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    return span.get_text(strip=True)
        return None
    
    def _extract_fuel_type(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract fuel type"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Fuel Type' in text or 'Fuel' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    return span.get_text(strip=True)
        return None
    
    def _extract_engine(self, soup: BeautifulSoup) -> Optional[str]:
        """
        Extract engine information from bid.cars HTML with multiple fallback strategies.
        
        Args:
            soup: BeautifulSoup object of the page
            
        Returns:
            Engine specification string or None if not found
        """
        
        # Strategy 1: Look in the structured JSON-LD schema data
        try:
            schema_script = soup.find('script', type='application/ld+json', 
                                    string=re.compile(r'"vehicleEngine"'))
            if schema_script:
                import json
                data = json.loads(schema_script.string)
                if isinstance(data, dict) and 'vehicleEngine' in data:
                    engine_info = data['vehicleEngine']
                    if isinstance(engine_info, dict):
                        # Try to get the engineType or name field
                        engine = engine_info.get('engineType') or engine_info.get('name')
                        if engine:
                            return engine.strip()
        except (json.JSONDecodeError, AttributeError, KeyError):
            pass
        
        # Strategy 2: Look in tertiary-info box (main specs section)
        tertiary_info = soup.find('div', id='tertiary-info')
        if tertiary_info:
            options = tertiary_info.find_all('div', class_='option')
            for opt in options:
                label = opt.get_text(strip=True)
                # Look for "Engine" at the start of the text
                if label.startswith('Engine'):
                    span = opt.find('span', class_='right-info')
                    if span:
                        engine_text = span.get_text(strip=True)
                        if engine_text:
                            return engine_text
        
        # Strategy 3: Look in "more-specs" section (expanded specifications)
        more_specs = soup.find('div', class_='more-specs')
        if more_specs:
            options = more_specs.find_all('div', class_='option')
            for opt in options:
                text = opt.get_text(strip=True)
                # Match "Engine" followed by specification
                if text.startswith('Engine'):
                    span = opt.find('span', class_='right-info')
                    if span:
                        engine_text = span.get_text(strip=True)
                        if engine_text:
                            return engine_text
        
        # Strategy 4: Search all options with class 'option' for Engine label
        all_options = soup.find_all('div', class_='option')
        for opt in all_options:
            # Get direct text content (not nested spans)
            label_text = opt.get_text(separator='|', strip=True).split('|')[0]
            
            if 'engine' in label_text.lower() and label_text.strip().lower() == 'engine':
                span = opt.find('span', class_='right-info')
                if span:
                    engine_text = span.get_text(strip=True)
                    if engine_text and engine_text.lower() not in ['', 'n/a', 'unknown']:
                        return engine_text
        
        # Strategy 5: Look in the extra-information specs section
        specs_div = soup.find('div', class_='specs')
        if specs_div:
            # Engine info often appears in span elements with specific patterns
            spans = specs_div.find_all('span')
            for span in spans:
                text = span.get_text(strip=True)
                # Look for patterns like "1.5L", "4 cyl", "160HP"
                if re.search(r'\d+\.?\d*L', text):
                    return text
        
        # Strategy 6: Parse from the lot name/title if it contains engine info
        lot_name = soup.find('h2', class_='title_lot')
        if lot_name:
            title = lot_name.get_text(strip=True)
            # Sometimes engine size is in the title
            engine_match = re.search(r'(\d+\.?\d*L\s+(?:V\d+|I\d+|[A-Z]+\d+)?)', title, re.IGNORECASE)
            if engine_match:
                return engine_match.group(1)
        
        return None
    
    def _extract_cylinders(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract cylinders"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Cylinders' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    return span.get_text(strip=True)
        return None
    
    def _extract_drive_line_type(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract drive line type"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Drive Type' in text or 'Drive Line Type' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    return span.get_text(strip=True)
        return None
    
    def _extract_body_style(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract body style"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Body' in text and 'Style' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    return span.get_text(strip=True)
        return None
    
    def _extract_location(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract location"""
        # Look in lot-info ul
        lot_info = soup.find('ul', class_='lot-info')
        if lot_info:
            location_li = lot_info.find('li', class_='location')
            if location_li:
                text = location_li.get_text(strip=True)
                # Remove "Location:" prefix
                return re.sub(r'^Location:\s*', '', text)
        return None
    
    def _extract_shipping_from(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract shipping from"""
        lot_info = soup.find('ul', class_='lot-info')
        if lot_info:
            terminal_li = lot_info.find('li', class_='terminal')
            if terminal_li:
                text = terminal_li.get_text(strip=True)
                return re.sub(r'^Shipping from:\s*', '', text)
        return None
    
    def _extract_seller(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract seller"""
        # Method 1: In lot-info header
        lot_info = soup.find('ul', class_='lot-info')
        if lot_info:
            seller_li = lot_info.find('li', class_='seller_header')
            if seller_li:
                text = seller_li.get_text(strip=True)
                return re.sub(r'^Seller:\s*', '', text)
        
        # Method 2: In options list
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Seller' in text and opt.get_text().strip().startswith('Seller'):
                span = opt.find('span', class_='right-info')
                if span:
                    return span.get_text(strip=True)
        
        return None
    
    def _extract_sale_document(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract sale document"""
        lot_info = soup.find('ul', class_='lot-info')
        if lot_info:
            doc_li = lot_info.find('li', class_='doc_header')
            if doc_li:
                text = doc_li.get_text(strip=True)
                return re.sub(r'^Sale Document:\s*', '', text)
        
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Sale Document' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    return span.get_text(strip=True)
        
        return None
    
    def _extract_status(self, soup: BeautifulSoup) -> Optional[str]:
        """
        FIXED: Extract status (sold/not_sold) - NOT the price
        """
        try:
            # Method 1: Sales history table - EXCLUDE PRICE SPANS
            sales_table = soup.find('table', class_='sales-history-table')
            if sales_table:
                rows = sales_table.find_all('tr')
                if len(rows) > 1:
                    last_row = rows[-1]
                    
                    # Find all spans with class 'status'
                    status_spans = last_row.find_all('span', class_='status')
                    
                    for span in status_spans:
                        # SKIP if this span also has 'price' class
                        if 'price' in span.get('class', []):
                            continue
                        
                        status_text = span.get_text(strip=True).lower()
                        
                        # Skip if it looks like a price
                        if '$' in status_text or re.search(r'\d{3,}', status_text):
                            continue
                        
                        # Map status variations
                        if 'sold' in status_text and 'not' not in status_text:
                            logger.debug(f"Found status: sold")
                            return 'sold'
                        elif 'not sold' in status_text or 'not_sold' in status_text:
                            logger.debug(f"Found status: not_sold")
                            return 'not_sold'
                        elif status_text and status_text not in ['---', '******', 'null', '']:
                            logger.debug(f"Found status: {status_text}")
                            return status_text
            
            # Method 2: Check for archived/finished indicators
            archived_msg = soup.find('div', id='archieved-message')
            if archived_msg:
                # If archived, determine if sold based on final bid
                final_bid = self._extract_final_bid(soup)
                if final_bid and final_bid > 0:
                    logger.debug(f"Archived with bid ${final_bid} - assuming sold")
                    return 'sold'
                else:
                    logger.debug(f"Archived with no bid - assuming not_sold")
                    return 'not_sold'
            
            # Method 3: Check item-time div
            item_time = soup.find('div', class_='item-time')
            if item_time:
                text = item_time.get_text(strip=True).lower()
                if 'finished' in text:
                    logger.debug(f"Found status: finished")
                    return 'finished'
            
            # Method 4: Check live auction indicators
            live_section = soup.find('div', class_='box live_auction_sec')
            if live_section:
                indicator = live_section.find('span', class_='indicator')
                if indicator:
                    classes = indicator.get('class', [])
                    if 'red' in classes:
                        return 'finished'
                    elif 'green' in classes:
                        return 'active'
            
            return None
        
        except Exception as e:
            logger.error(f"Error extracting status: {e}")
            return None
    
    
    def _extract_odometer(self, soup: BeautifulSoup) -> Optional[int]:
        """Extract odometer"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Odometer' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    odometer_text = span.get_text(strip=True)
                    # Extract number from "32 431 mi"
                    numbers = re.findall(r'\d+', odometer_text.replace(',', '').replace(' ', ''))
                    if numbers and len(numbers) > 0:
                        try:
                            return int(numbers[0])
                        except (ValueError, IndexError, TypeError):
                            pass
        return None
    
    def _extract_loss(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract loss"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if text.strip().startswith('Loss'):
                span = opt.find('span', class_='right-info')
                if span:
                    return span.get_text(strip=True)
        return None
    
    def _extract_primary_damage(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract primary damage"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Primary damage' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    damage = span.get_text(strip=True)
                    return None if damage == '-' else damage
        return None
    
    def _extract_secondary_damage(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract secondary damage"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Secondary damage' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    damage = span.get_text(strip=True)
                    return None if damage == '-' else damage
        return None
    
    def _extract_keys_available(self, soup: BeautifulSoup) -> Optional[bool]:
        """Extract keys available"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if text.strip().startswith('Key'):
                span = opt.find('span', class_='right-info')
                if span:
                    key_text = span.get_text(strip=True).lower()
                    return 'present' in key_text
        return None
    
    def _extract_condition(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract condition / start code"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Start code' in text or 'start_code' in opt.get('class', []):
                span = opt.find('span', class_='right-info')
                if span:
                    condition = span.get_text(strip=True).lower()
                    if 'run and drive' in condition:
                        return 'run_and_drives'
                    elif 'starts' in condition:
                        return 'starts'
                    else:
                        return condition
        return None
    
    def _extract_final_bid(self, soup: BeautifulSoup) -> Optional[float]:
        """
        FIXED: Extract final bid from HTML - improved to avoid getting status
        """
        try:
            # Method 1: Sales history table - LOOK FOR PRICE SPAN SPECIFICALLY
            sales_table = soup.find('table', class_='sales-history-table')
            if sales_table:
                rows = sales_table.find_all('tr')
                if len(rows) > 1:
                    last_row = rows[-1]
                    
                    # Find the span that has BOTH 'status' and 'price' classes
                    price_span = last_row.find('span', class_='status price')
                    if price_span:
                        price_text = price_span.get_text(strip=True)
                        # Extract number from "$3,125" or "$3,125 USD"
                        price_match = re.search(r'\$\s*([\d,]+(?:\.\d{2})?)', price_text)
                        if price_match:
                            try:
                                value = float(price_match.group(1).replace(',', ''))
                                logger.debug(f"Found final_bid in sales table: ${value}")
                                return value
                            except:
                                pass
                    
                    # Alternative: Look through all td elements for price pattern
                    for td in last_row.find_all('td'):
                        text = td.get_text(strip=True)
                        # Look for price pattern but exclude dates
                        if '$' in text:
                            price_match = re.search(r'\$\s*([\d,]+(?:\.\d{2})?)', text)
                            if price_match:
                                try:
                                    value = float(price_match.group(1).replace(',', ''))
                                    # Sanity check: price should be reasonable (not a year or date)
                                    if 100 <= value <= 500000:
                                        logger.debug(f"Found final_bid in td: ${value}")
                                        return value
                                except:
                                    pass
            
            # Method 2: Bidding info section
            bidding_info = soup.find('div', id='bidding-info')
            if bidding_info:
                price_elem = bidding_info.find('span', class_='price current_bid')
                if price_elem:
                    price_text = price_elem.get_text(strip=True)
                    price_match = re.search(r'\$\s*([\d,]+(?:\.\d{2})?)', price_text)
                    if price_match:
                        try:
                            value = float(price_match.group(1).replace(',', ''))
                            logger.debug(f"Found final_bid in bidding info: ${value}")
                            return value
                        except:
                            pass
            
            # Method 3: lot-price-info section
            lot_price = soup.find('div', class_='lot-price-info')
            if lot_price:
                price_elem = lot_price.find('span', class_='price current_bid')
                if price_elem:
                    price_text = price_elem.get_text(strip=True)
                    price_match = re.search(r'\$\s*([\d,]+(?:\.\d{2})?)', price_text)
                    if price_match:
                        try:
                            value = float(price_match.group(1).replace(',', ''))
                            logger.debug(f"Found final_bid in lot-price-info: ${value}")
                            return value
                        except:
                            pass
            
            return None
        
        except Exception as e:
            logger.error(f"Error extracting final bid: {e}")
            return None
    
    def _extract_acv(self, soup: BeautifulSoup) -> Optional[float]:
        """Extract ACV (Actual Cash Value)"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'ACV / ERC' in text or 'ACV' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    acv_text = span.get_text(strip=True)
                    # Extract first price from "$16,610 USD / $0 USD"
                    price_match = re.search(r'\$([\d,]+(?:\.\d{2})?)', acv_text)
                    if price_match:
                        try:
                            return float(price_match.group(1).replace(',', ''))
                        except:
                            pass
        return None
    
    def _extract_erc(self, soup: BeautifulSoup) -> Optional[float]:
        """Extract ERC (Estimated Repair Cost) - second value if ACV / ERC format"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'ACV / ERC' in text or 'ERC' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    erc_text = span.get_text(strip=True)
                    # Extract both prices
                    prices = re.findall(r'\$([\d,]+(?:\.\d{2})?)', erc_text)
                    if len(prices) > 1:
                        try:
                            return float(prices[1].replace(',', ''))
                        except:
                            pass
                    elif prices:
                        # fallback: if only one price exists
                        try:
                            return float(prices[0].replace(',', ''))
                        except:
                            pass
        return None
    
    def _extract_restraint_system(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract restraint system"""
        options = soup.find_all('div', class_='option')
        for opt in options:
            text = opt.get_text()
            if 'Restraint' in text and 'System' in text:
                span = opt.find('span', class_='right-info')
                if span:
                    return span.get_text(strip=True)
        return None
