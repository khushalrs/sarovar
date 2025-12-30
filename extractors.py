#!/usr/bin/env python3
"""
Supplier-specific extractors for villa data
"""

import re
import json
import logging
import xml.etree.ElementTree as ET
import time
from collections import Counter
from typing import Dict, List, Optional
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup, Tag

# Try to import Playwright (optional)
try:
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False


class BaseExtractor:
    """Base extractor with common utilities"""
    
    def __init__(self, scraper):
        self.scraper = scraper
        self.supplier_name = ""
        self.supplier_website = ""
        self.base_url = ""
    
    def generate_listing_id(self, url: str) -> str:
        """Generate unique listing ID from URL"""
        parsed = urlparse(url)
        path_parts = [p for p in parsed.path.split('/') if p]
        if path_parts:
            slug = path_parts[-1]
            # Clean slug
            slug = re.sub(r'[^a-zA-Z0-9_-]', '', slug)
            if slug:
                return slug
        # Fallback to hash
        import hashlib
        return hashlib.md5(url.encode()).hexdigest()[:12]
    
    def extract_text(self, soup: BeautifulSoup, selectors: List[str]) -> Optional[str]:
        """Try multiple selectors to extract text"""
        for selector in selectors:
            elem = soup.select_one(selector)
            if elem:
                text = elem.get_text(strip=True)
                if text:
                    return self.scraper.clean_text(text)
        return None
    
    def extract_number_from_text(self, text: str) -> Optional[int]:
        """Extract first number from text"""
        if not text:
            return None
        match = re.search(r'\d+', str(text))
        return int(match.group()) if match else None
    
    def extract_amenities(self, soup: BeautifulSoup) -> List[str]:
        """Extract amenities list"""
        amenities = []
        
        # Common selectors for amenities
        amenity_selectors = [
            '.amenities', '.amenity', '.facilities', '.facility',
            '[class*="amenity"]', '[class*="facility"]', '[class*="feature"]'
        ]
        
        for selector in amenity_selectors:
            containers = soup.select(selector)
            for container in containers:
                items = container.find_all(['li', 'span', 'div'], recursive=False)
                for item in items:
                    text = item.get_text(strip=True)
                    if text and len(text) < 100:  # Reasonable amenity length
                        amenities.append(text)
        
        # Deduplicate
        seen = set()
        unique_amenities = []
        for amenity in amenities:
            amenity_lower = amenity.lower()
            if amenity_lower not in seen:
                seen.add(amenity_lower)
                unique_amenities.append(amenity)
        
        return unique_amenities[:30]  # Limit to 30
    
    def infer_pool(self, soup: BeautifulSoup, amenities: List[str]) -> Optional[bool]:
        """Infer if property has pool"""
        text_content = soup.get_text().lower()
        amenity_text = ' '.join(amenities).lower()
        
        pool_indicators = ['pool', 'swimming', 'dip pool', 'infinity pool']
        if any(indicator in text_content or indicator in amenity_text for indicator in pool_indicators):
            return True
        return None
    
    def infer_beachfront(self, soup: BeautifulSoup) -> Optional[bool]:
        """Infer if property is beachfront"""
        text_content = soup.get_text().lower()
        beachfront_indicators = ['beachfront', 'beach front', 'oceanfront', 'ocean front', 'on the beach', 'beach access']
        if any(indicator in text_content for indicator in beachfront_indicators):
            return True
        return None
    
    def infer_staff_included(self, soup: BeautifulSoup) -> Optional[bool]:
        """Infer if staff is included"""
        text_content = soup.get_text().lower()
        staff_indicators = ['chef included', 'housekeeping included', 'staff included', 'butler', 'concierge included']
        if any(indicator in text_content for indicator in staff_indicators):
            return True
        return None
    
    def extract_meals_info(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract meals inclusion information"""
        text_content = soup.get_text()
        
        # Look for meal-related text
        meal_patterns = [
            r'breakfast\s+(?:included|provided)',
            r'all\s+meals\s+(?:included|provided)',
            r'meals\s+(?:included|provided)',
            r'dining\s+(?:included|provided)'
        ]
        
        for pattern in meal_patterns:
            match = re.search(pattern, text_content, re.IGNORECASE)
            if match:
                return match.group(0).title()
        
        return None
    
    def extract_location(self, soup: BeautifulSoup) -> Dict[str, Optional[str]]:
        """Extract location information"""
        location = {
            'country': None,
            'region': None,
            'city_or_area': None,
            'exact_address': None
        }
        
        # Try JSON-LD first
        json_ld = self.scraper.extract_json_ld(soup)
        for item in json_ld:
            if isinstance(item, dict) and 'address' in item:
                addr = item['address']
                if isinstance(addr, dict):
                    location['city_or_area'] = addr.get('addressLocality')
                    location['region'] = addr.get('addressRegion')
                    location['country'] = addr.get('addressCountry')
                    if 'streetAddress' in addr:
                        location['exact_address'] = addr['streetAddress']
        
        # Try meta tags
        if not location['city_or_area']:
            location['city_or_area'] = self.scraper.extract_meta_property(soup, 'og:locality')
        if not location['region']:
            location['region'] = self.scraper.extract_meta_property(soup, 'og:region')
        
        # Try to extract from text
        text_content = soup.get_text()
        
        # Common Indian regions
        indian_regions = ['Goa', 'Himachal Pradesh', 'Rajasthan', 'Kerala', 'Maharashtra', 'Karnataka', 'Tamil Nadu']
        for region in indian_regions:
            if region.lower() in text_content.lower():
                location['region'] = region
                break
        
        return location
    
    def extract_pricing(self, soup: BeautifulSoup) -> Dict:
        """Extract pricing information"""
        pricing = {
            'currency': None,
            'price_from_per_night': None,
            'pricing_notes': None,
            'minimum_stay_nights': None
        }
        
        text_content = soup.get_text()
        
        # Extract price
        price_patterns = [
            r'(?:from|starting|from)\s*(?:₹|INR|Rs\.?|USD|\$|€|£)\s*(\d+(?:[,\d]+)?)',
            r'(?:₹|INR|Rs\.?|USD|\$|€|£)\s*(\d+(?:[,\d]+)?)\s*(?:per\s+night|/night|pn)',
            r'(\d+(?:[,\d]+)?)\s*(?:₹|INR|Rs\.?|USD|\$|€|£)\s*(?:per\s+night|/night|pn)'
        ]
        
        for pattern in price_patterns:
            match = re.search(pattern, text_content, re.IGNORECASE)
            if match:
                price_str = match.group(1).replace(',', '')
                try:
                    pricing['price_from_per_night'] = float(price_str)
                    # Detect currency
                    if '₹' in match.group(0) or 'INR' in match.group(0) or 'Rs' in match.group(0):
                        pricing['currency'] = 'INR'
                    elif '$' in match.group(0) or 'USD' in match.group(0):
                        pricing['currency'] = 'USD'
                    elif '€' in match.group(0) or 'EUR' in match.group(0):
                        pricing['currency'] = 'EUR'
                    break
                except:
                    pass
        
        # Extract minimum stay
        min_stay_patterns = [
            r'minimum\s+(?:stay|nights?)\s*(?:of|:)?\s*(\d+)',
            r'(\d+)\s+(?:night|nights?)\s+minimum'
        ]
        for pattern in min_stay_patterns:
            match = re.search(pattern, text_content, re.IGNORECASE)
            if match:
                pricing['minimum_stay_nights'] = int(match.group(1))
                break
        
        return pricing
    
    def extract_property_specs(self, soup: BeautifulSoup) -> Dict:
        """Extract property specifications"""
        specs = {
            'max_guests': None,
            'bedrooms': None,
            'bathrooms': None,
            'property_type': 'villa'
        }
        
        text_content = soup.get_text()
        
        # Extract bedrooms
        bedroom_patterns = [
            r'(\d+)\s*(?:bedroom|bedrooms?|beds?)',
            r'(?:bedroom|bedrooms?|beds?)\s*(?::|\-)?\s*(\d+)'
        ]
        for pattern in bedroom_patterns:
            match = re.search(pattern, text_content, re.IGNORECASE)
            if match:
                specs['bedrooms'] = int(match.group(1))
                break
        
        # Extract bathrooms
        bathroom_patterns = [
            r'(\d+)\s*(?:bathroom|bathrooms?|baths?)',
            r'(?:bathroom|bathrooms?|baths?)\s*(?::|\-)?\s*(\d+)'
        ]
        for pattern in bathroom_patterns:
            match = re.search(pattern, text_content, re.IGNORECASE)
            if match:
                specs['bathrooms'] = int(match.group(1))
                break
        
        # Extract max guests
        guest_patterns = [
            r'(\d+)\s*(?:guest|guests?|people|persons?)',
            r'(?:accommodates|sleeps?|fits?)\s*(?:up\s+to\s+)?(\d+)',
            r'(\d+)\s*(?:person|people)\s*(?:villa|property)'
        ]
        for pattern in guest_patterns:
            match = re.search(pattern, text_content, re.IGNORECASE)
            if match:
                specs['max_guests'] = int(match.group(1))
                break
        
        # Determine property type
        text_lower = text_content.lower()
        if 'apartment' in text_lower:
            specs['property_type'] = 'apartment'
        elif 'bungalow' in text_lower:
            specs['property_type'] = 'bungalow'
        elif 'estate' in text_lower:
            specs['property_type'] = 'estate'
        elif 'cottage' in text_lower:
            specs['property_type'] = 'cottage'
        
        return specs
    
    def create_base_property(self, listing_url: str) -> Dict:
        """Create base property dictionary with all fields"""
        return {
            "supplier_name": self.supplier_name,
            "supplier_website": self.supplier_website,
            "listing_url": listing_url,
            "listing_id": self.generate_listing_id(listing_url),
            "title": None,
            "short_description": None,
            "full_description_html": None,
            "country": None,
            "region": None,
            "city_or_area": None,
            "exact_address": None,
            "latitude": None,
            "longitude": None,
            "max_guests": None,
            "bedrooms": None,
            "bathrooms": None,
            "property_type": "villa",
            "pool": None,
            "beachfront": None,
            "staff_included": None,
            "meals_included": None,
            "amenities": [],  # Can be list of strings or list of dicts with details
            "amenities_detailed": [],  # Always list of dicts with full details
            "tags": [],
            "check_in_time": None,
            "check_out_time": None,
            "currency": None,
            "price_from_per_night": None,
            "pricing_notes": None,
            "minimum_stay_nights": None,
            "cancellation_policy_summary": None,
            "cover_image_url": None,
            "image_gallery_urls": []
        }


class StayVistaExtractor(BaseExtractor):
    """Extractor for Stay Vista (stayvista.com)"""
    
    def __init__(self, scraper):
        super().__init__(scraper)
        self.supplier_name = "Stay Vista"
        self.supplier_website = "stayvista.com"
        self.base_url = "https://www.stayvista.com"
    
    def extract_listing_urls(self, collection_url: str) -> List[str]:
        """Extract all listing URLs from Stay Vista using sitemap"""
        urls = []
        
        # Stay Vista uses sitemaps - fetch from sitemaps for complete list
        sitemaps = [
            'https://www.stayvista.com/villas-sitemap.xml',
            'https://www.stayvista.com/poolvillas-sitemap.xml'
        ]
        
        import xml.etree.ElementTree as ET
        
        for sitemap_url in sitemaps:
            try:
                # Check robots.txt first
                if not self.scraper.robots_checker.can_fetch(sitemap_url):
                    continue
                
                # Fetch sitemap directly as XML (not through BeautifulSoup)
                response = self.scraper.session.get(sitemap_url, timeout=30)
                if response.status_code == 200:
                    # Parse XML sitemap
                    try:
                        root = ET.fromstring(response.content)
                        # Find all <loc> tags (URLs in sitemap)
                        # Handle both with and without namespace
                        namespaces = {'ns': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
                        locs = root.findall('.//ns:loc', namespaces)
                        if not locs:
                            # Try without namespace
                            locs = root.findall('.//loc')
                        
                        for loc in locs:
                            url = loc.text if hasattr(loc, 'text') else str(loc)
                            if url and '/villa/' in url:
                                urls.append(url)
                    except Exception as e:
                        # Fallback: try to extract URLs from text using regex
                        content = response.text
                        villa_urls = re.findall(r'https://www\.stayvista\.com/villa/[^\s<>"\']+', content)
                        urls.extend(villa_urls)
            except Exception as e:
                # If sitemap fails, will fall back to scraping collection page
                pass
        
        # If sitemap didn't work, fall back to scraping collection pages
        if not urls:
            soup = self.scraper.fetch_page(collection_url)
            if soup:
                # Find property links - common patterns
                link_patterns = [
                    'a[href*="/villa/"]',
                    'a[href*="/property/"]',
                    'a[href*="/stay/"]',
                    '.property-card a',
                    '.villa-card a',
                    '.listing-card a'
                ]
                
                for pattern in link_patterns:
                    try:
                        links = soup.select(pattern)
                        for link in links:
                            href = link.get('href', '')
                            if href:
                                full_url = self.scraper.normalize_url(href, self.base_url)
                                if '/villa/' in full_url and full_url not in urls:
                                    urls.append(full_url)
                    except:
                        continue
                
                # Also check all links
                for link in soup.find_all('a', href=True):
                    href = link.get('href', '')
                    if href and '/villa/' in href:
                        full_url = self.scraper.normalize_url(href, self.base_url)
                        if full_url not in urls:
                            urls.append(full_url)
        
        return list(set(urls))  # Deduplicate
    
    def extract_property_data(self, listing_url: str) -> Optional[Dict]:
        """Extract property data from Stay Vista listing"""
        soup = self.scraper.fetch_page(listing_url)
        if not soup:
            return None
        
        data = self.create_base_property(listing_url)
        
        # Stay Vista uses Next.js - extract data from __NEXT_DATA__ script tag
        next_data_script = soup.find('script', id='__NEXT_DATA__')
        property_data = None
        
        if next_data_script and next_data_script.string:
            try:
                next_data = json.loads(next_data_script.string)
                page_props = next_data.get('props', {}).get('pageProps', {})
                property_details_obj = page_props.get('propertyDetailsObj', {})
                
                if property_details_obj and 'data' in property_details_obj:
                    prop_details_data = property_details_obj['data']
                    property_data = prop_details_data.get('property_detail', {})
                    
                    # Extract basic property info
                    if property_data:
                        # Title
                        if not data['title'] and property_data.get('vista_name'):
                            data['title'] = property_data['vista_name']
                        
                        # Location
                        if property_data.get('city'):
                            data['city_or_area'] = property_data['city'].title()
                        if property_data.get('state'):
                            data['region'] = property_data['state'].title()
                        data['country'] = 'India'
                        
                        # Property specs
                        if property_data.get('number_of_rooms'):
                            data['bedrooms'] = int(property_data['number_of_rooms'])
                        if property_data.get('max_occupancy'):
                            data['max_guests'] = int(property_data['max_occupancy'])
                        
                        # Bathrooms
                        private_baths = property_data.get('no_of_private_bathrooms', 0) or 0
                        shared_baths = property_data.get('no_of_shared_bathrooms', 0) or 0
                        total_baths = int(private_baths) + int(shared_baths)
                        if total_baths > 0:
                            data['bathrooms'] = total_baths
                        
                        # Check-in/Check-out times
                        if property_data.get('checkin_time'):
                            checkin = property_data['checkin_time'].lower()
                            # Handle formats like "2:00pm" or "2pm" or "14:00"
                            checkin = checkin.replace('pm', '').replace('am', '').strip()
                            if ':' not in checkin:
                                # If just a number, assume PM if > 12, otherwise add :00
                                try:
                                    hour = int(checkin)
                                    if hour < 12 and 'pm' in property_data['checkin_time'].lower():
                                        hour += 12
                                    checkin = f"{hour}:00"
                                except:
                                    checkin = f"{checkin}:00"
                            data['check_in_time'] = checkin
                        if property_data.get('checkout_time'):
                            checkout = property_data['checkout_time'].lower()
                            checkout = checkout.replace('pm', '').replace('am', '').strip()
                            if ':' not in checkout:
                                try:
                                    hour = int(checkout)
                                    if hour < 12 and 'pm' in property_data['checkout_time'].lower():
                                        hour += 12
                                    checkout = f"{hour}:00"
                                except:
                                    checkout = f"{checkout}:00"
                            data['check_out_time'] = checkout
                        
                        # Ratings
                        if property_data.get('ratings'):
                            rating = float(property_data['ratings'])
                            if not isinstance(data.get('tags'), list):
                                data['tags'] = []
                            data['tags'].append(f'rating-{rating}')
                            if property_data.get('rating_description'):
                                data['tags'].append(property_data['rating_description'])
                        
                        # Reviews count
                        if property_data.get('feedbacks_count'):
                            reviews_count = property_data['feedbacks_count']
                            if not isinstance(data.get('tags'), list):
                                data['tags'] = []
                            data['tags'].append(f'{reviews_count}-reviews')
                        
                        # Coordinates
                        if property_data.get('latitude'):
                            try:
                                data['latitude'] = float(property_data['latitude'])
                            except:
                                pass
                        if property_data.get('longitude'):
                            try:
                                data['longitude'] = float(property_data['longitude'])
                            except:
                                pass
                        
                        # Description
                        if property_data.get('description'):
                            data['short_description'] = property_data['description'][:500]
                        if property_data.get('location_description'):
                            data['full_description_html'] = property_data['location_description']
                        
                        # Minimum stay
                        if property_data.get('min_number_of_nights'):
                            data['minimum_stay_nights'] = int(property_data['min_number_of_nights'])
                        
                        # Property type
                        if property_data.get('property_type'):
                            prop_type = property_data['property_type'].lower()
                            if 'entire' in prop_type:
                                data['property_type'] = 'villa'
                            elif 'room' in prop_type:
                                data['property_type'] = 'apartment'
                        
                    # Extract amenities from prop_details_data
                    if prop_details_data:
                        amenities_list = prop_details_data.get('amenities', {})
                        if isinstance(amenities_list, dict) and 'sorted' in amenities_list:
                            amenities_list = amenities_list['sorted']
                        elif not isinstance(amenities_list, list):
                            amenities_list = []
                        
                        if amenities_list:
                            data['amenities'] = []
                            for amenity in amenities_list:
                                if isinstance(amenity, dict):
                                    amenity_name = amenity.get('name') or amenity.get('amenity_name') or amenity.get('title')
                                    if amenity_name:
                                        # Include rate if available
                                        rate = amenity.get('rate')
                                        comment = amenity.get('comment')
                                        if rate or comment:
                                            amenity_str = amenity_name
                                            if rate:
                                                amenity_str += f" (₹{rate}"
                                                if comment:
                                                    amenity_str += f" {comment}"
                                                amenity_str += ")"
                                            data['amenities'].append(amenity_str)
                                        else:
                                            data['amenities'].append(amenity_name)
                                elif isinstance(amenity, str):
                                    data['amenities'].append(amenity)
                        
                        # Extract spaces/rooms details
                        spaces_list = prop_details_data.get('space', [])
                        if spaces_list and isinstance(spaces_list, list):
                            spaces_html = '<div class="spaces"><h3>Spaces</h3>'
                            for space in spaces_list:
                                if isinstance(space, dict):
                                    space_title = space.get('title') or space.get('space_name')
                                    space_subtitle = space.get('sub_title') or space.get('subtitle')
                                    space_desc = space.get('description') or space.get('description_array')
                                    
                                    if space_title:
                                        spaces_html += f'<div class="space"><h4>{space_title}</h4>'
                                        if space_subtitle:
                                            spaces_html += f'<p class="subtitle">{space_subtitle}</p>'
                                        if space_desc:
                                            if isinstance(space_desc, str):
                                                # Handle PHP serialized arrays
                                                if space_desc.startswith('a:'):
                                                    # Try to extract readable text
                                                    import re
                                                    text_matches = re.findall(r's:\d+:"([^"]+)"', space_desc)
                                                    if text_matches:
                                                        space_desc = ' '.join(text_matches)
                                                spaces_html += f'<p>{space_desc}</p>'
                                        spaces_html += '</div>'
                            spaces_html += '</div>'
                            if data.get('full_description_html'):
                                data['full_description_html'] += spaces_html
                            else:
                                data['full_description_html'] = spaces_html
                        
                        # Extract refund policy
                        refund_policy = prop_details_data.get('refund_policy', {})
                        if refund_policy:
                            if isinstance(refund_policy, dict):
                                policy_text = refund_policy.get('description') or refund_policy.get('policy_text') or refund_policy.get('content')
                                if policy_text:
                                    data['cancellation_policy_summary'] = policy_text[:500]
                        
                        # Extract rules
                        rules = prop_details_data.get('rule', {})
                        if rules and isinstance(rules, dict):
                            rules_text = rules.get('description') or rules.get('content') or rules.get('rules_text')
                            if rules_text:
                                if data.get('full_description_html'):
                                    data['full_description_html'] += f'<div class="rules"><h3>House Rules</h3><p>{rules_text}</p></div>'
                        
                        # Extract FAQ
                        faq_list = prop_details_data.get('faq', [])
                        if faq_list and isinstance(faq_list, list):
                            faq_html = '<div class="faq"><h3>FAQ</h3>'
                            for faq in faq_list[:10]:  # Limit to 10 FAQs
                                if isinstance(faq, dict):
                                    question = faq.get('question') or faq.get('title')
                                    answer = faq.get('answer') or faq.get('description')
                                    if question:
                                        faq_html += f'<div class="faq-item"><h4>{question}</h4>'
                                        if answer:
                                            faq_html += f'<p>{answer}</p>'
                                        faq_html += '</div>'
                            faq_html += '</div>'
                            if data.get('full_description_html'):
                                data['full_description_html'] += faq_html
                        
                        # Check for pool in amenities
                        if data.get('amenities'):
                            pool_keywords = ['pool', 'swimming']
                            if any(keyword in ' '.join(data['amenities']).lower() for keyword in pool_keywords):
                                data['pool'] = True
                        
                        # Extract meals information
                        meals_info = prop_details_data.get('meals', {})
                        if meals_info:
                            if isinstance(meals_info, dict):
                                meals_text = []
                                if meals_info.get('breakfast_included'):
                                    meals_text.append('Breakfast included')
                                if meals_info.get('meals_available'):
                                    meals_text.append('Meals available')
                                if meals_info.get('description'):
                                    meals_text.append(meals_info['description'])
                                if meals_text:
                                    data['meals_included'] = ', '.join(meals_text)
                        
                        # Extract pricing from pageProps (might be in pricingData)
                        pricing_data = page_props.get('pricingData', {})
                        if pricing_data and isinstance(pricing_data, dict):
                            # Look for base price or starting price
                            base_price = (pricing_data.get('base_price') or 
                                        pricing_data.get('price') or 
                                        pricing_data.get('starting_price') or
                                        pricing_data.get('min_price'))
                            if base_price:
                                try:
                                    data['price_from_per_night'] = float(base_price)
                                    data['currency'] = 'INR'
                                except:
                                    pass
                        
                        # Extract tags/badges
                        if property_data:
                            group_tags = property_data.get('groupTags', {})
                            if group_tags:
                                if not isinstance(data.get('tags'), list):
                                    data['tags'] = []
                                banner_tags = group_tags.get('banner_tags', [])
                                for tag in banner_tags:
                                    if isinstance(tag, dict) and tag.get('name'):
                                        data['tags'].append(tag['name'])
                            
                            # Check for staff
                            if property_data.get('staff_available') or property_data.get('caretaker_available'):
                                data['staff_included'] = True
                        
            except Exception as e:
                # If JSON parsing fails, continue with HTML extraction
                pass
        
        # Extract JSON-LD structured data first (Stay Vista uses this extensively)
        json_ld = self.scraper.extract_json_ld(soup)
        for item in json_ld:
            if isinstance(item, dict):
                # Look for Hotel, VacationRental, or Product types
                if item.get('@type') in ['Hotel', 'VacationRental', 'Product', 'LodgingBusiness']:
                    # Extract title
                    if 'name' in item and not data['title']:
                        data['title'] = item['name']
                    
                    # Extract description
                    if 'description' in item and not data['short_description']:
                        desc = item['description']
                        if isinstance(desc, str):
                            data['short_description'] = desc[:500]
                    
                    # Extract address/location
                    if 'address' in item:
                        addr = item['address']
                        if isinstance(addr, dict):
                            if 'addressLocality' in addr and not data['city_or_area']:
                                data['city_or_area'] = addr['addressLocality']
                            if 'addressRegion' in addr and not data['region']:
                                data['region'] = addr['addressRegion']
                            if 'addressCountry' in addr and not data['country']:
                                country = addr['addressCountry']
                                if isinstance(country, dict):
                                    country = country.get('name', country)
                                # Normalize country code to full name
                                if country in ['IN', 'IND']:
                                    country = 'India'
                                data['country'] = country
                            if 'streetAddress' in addr and not data['exact_address']:
                                data['exact_address'] = addr['streetAddress']
                    
                    # Extract geo coordinates
                    if 'geo' in item:
                        geo = item['geo']
                        if isinstance(geo, dict):
                            if 'latitude' in geo and not data['latitude']:
                                try:
                                    data['latitude'] = float(geo['latitude'])
                                except:
                                    pass
                            if 'longitude' in geo and not data['longitude']:
                                try:
                                    data['longitude'] = float(geo['longitude'])
                                except:
                                    pass
                    
                    # Extract number of rooms/bedrooms
                    if 'numberOfRooms' in item and not data['bedrooms']:
                        try:
                            data['bedrooms'] = int(item['numberOfRooms'])
                        except:
                            pass
                    
                    # Extract images from JSON-LD
                    for img_field in ['image', 'photo']:
                        if img_field in item:
                            img_value = item[img_field]
                            if isinstance(img_value, str):
                                full_url = self.scraper.normalize_url(img_value, listing_url)
                                if full_url not in data['image_gallery_urls']:
                                    data['image_gallery_urls'].append(full_url)
                            elif isinstance(img_value, list):
                                for img in img_value:
                                    if isinstance(img, str):
                                        full_url = self.scraper.normalize_url(img, listing_url)
                                        if full_url not in data['image_gallery_urls']:
                                            data['image_gallery_urls'].append(full_url)
        
        # Fallback: Extract title from HTML if not in JSON-LD
        if not data['title']:
            title = self.extract_text(soup, [
                'h1', '.property-title', '.villa-title',
                '.property-name', '.villa-name', '[class*="title"]'
            ])
            if title:
                data['title'] = title
        
        # Fallback: Extract description from HTML
        if not data['short_description']:
            desc = self.extract_text(soup, [
                '.property-description', '.villa-description',
                '.description', '[class*="description"]',
                'meta[property="og:description"]'
            ])
            if desc:
                data['short_description'] = desc[:500]
        
        # Extract full description HTML
        desc_elem = soup.select_one('.property-description, .villa-description, .description')
        if desc_elem:
            data['full_description_html'] = str(desc_elem)
        
        # Extract location (if not from JSON-LD)
        if not data['country']:
            location = self.extract_location(soup)
            data.update(location)
            if not data['country']:
                data['country'] = 'India'
        
        # Extract property specs with improved patterns for Stay Vista
        text_content = soup.get_text()
        
        # Extract max guests - Stay Vista uses "Upto X Guests" or "Up to X Guests"
        if not data['max_guests']:
            guests_patterns = [
                r'(?:upto|up\s+to|max|maximum)\s*(\d+)\s*(?:guest|guests?)',
                r'(\d+)\s*(?:guest|guests?|people|persons?)\s*(?:capacity|accommodates?)',
                r'accommodates?\s*(?:up\s+to\s+)?(\d+)',
                r'sleeps?\s*(?:up\s+to\s+)?(\d+)'
            ]
            for pattern in guests_patterns:
                match = re.search(pattern, text_content, re.IGNORECASE)
                if match:
                    try:
                        data['max_guests'] = int(match.group(1))
                        break
                    except:
                        pass
        
        # Extract bedrooms - Stay Vista uses "X Rooms" or "X Bedrooms"
        if not data['bedrooms']:
            bedroom_patterns = [
                r'(\d+)\s*(?:room|rooms?)\s*(?:dot|•)',
                r'(\d+)\s*(?:bedroom|bedrooms?|beds?)',
                r'(?:room|bedroom|bed)s?\s*(?::|\-)?\s*(\d+)'
            ]
            for pattern in bedroom_patterns:
                match = re.search(pattern, text_content, re.IGNORECASE)
                if match:
                    try:
                        data['bedrooms'] = int(match.group(1))
                        break
                    except:
                        pass
        
        # Extract bathrooms - Stay Vista uses "X Baths" or "X Bathrooms"
        if not data['bathrooms']:
            bathroom_patterns = [
                r'(\d+)\s*(?:bath|baths?)\s*(?:dot|•)',
                r'(\d+)\s*(?:bathroom|bathrooms?)',
                r'(?:bathroom|bath)s?\s*(?::|\-)?\s*(\d+)'
            ]
            for pattern in bathroom_patterns:
                match = re.search(pattern, text_content, re.IGNORECASE)
                if match:
                    try:
                        data['bathrooms'] = int(match.group(1))
                        break
                    except:
                        pass
        
        # Fallback to general property specs extraction
        specs = self.extract_property_specs(soup)
        if not data['bedrooms']:
            data['bedrooms'] = specs.get('bedrooms')
        if not data['bathrooms']:
            data['bathrooms'] = specs.get('bathrooms')
        if not data['max_guests']:
            data['max_guests'] = specs.get('max_guests')
        if specs.get('property_type'):
            data['property_type'] = specs['property_type']
        
        # Extract star rating - Stay Vista shows "X.X of 5" or "X.X/5"
        rating_match = re.search(r'(\d+\.?\d*)\s*(?:of|out\s+of|/)\s*5', text_content, re.IGNORECASE)
        if rating_match:
            try:
                rating = float(rating_match.group(1))
                # Store in tags or create a rating field (we'll use tags for now)
                if 'tags' not in data or not isinstance(data['tags'], list):
                    data['tags'] = []
                data['tags'].append(f'rating-{rating}')
            except:
                pass
        
        # Extract price with better patterns for Stay Vista (look for base price, not amenity prices)
        if not data['price_from_per_night']:
            # Look for price patterns that indicate base price (not amenity add-ons)
            price_patterns = [
                r'₹\s*([\d,]+)\s*(?:per\s+night|/night|pn)\s*(?:\+|plus|and|\+)?\s*(?:taxes|tax)?',
                r'(?:for\s+\d+\s+rooms?\s+)?₹\s*([\d,]+)\s*(?:per\s+night|/night)',
                r'₹\s*([\d,]+)\s*(?:for\s+\d+\s+rooms?)',
            ]
            # Also try to find the first/main price (usually the base price appears first)
            all_prices = re.findall(r'₹\s*([\d,]+)', text_content)
            if all_prices:
                # Filter out very small prices (likely amenity add-ons) and very large ones
                valid_prices = []
                for price_str in all_prices:
                    try:
                        price_val = float(price_str.replace(',', ''))
                        # Base prices are usually between 5,000 and 500,000 INR
                        if 5000 <= price_val <= 500000:
                            valid_prices.append(price_val)
                    except:
                        pass
                if valid_prices:
                    # Use the smallest valid price as base price
                    data['price_from_per_night'] = min(valid_prices)
                    data['currency'] = 'INR'
            
            # If still no price, try the patterns
            if not data['price_from_per_night']:
                for pattern in price_patterns:
                    match = re.search(pattern, text_content, re.IGNORECASE)
                    if match:
                        try:
                            price_str = match.group(1).replace(',', '')
                            price_val = float(price_str)
                            if 5000 <= price_val <= 500000:  # Reasonable range
                                data['price_from_per_night'] = price_val
                                if not data['currency']:
                                    data['currency'] = 'INR'
                                break
                        except:
                            pass
        
        # Extract amenities (only if not already extracted from __NEXT_DATA__)
        if not data.get('amenities'):
            amenities = self.extract_amenities(soup)
            data['amenities'] = amenities
        
        # Infer boolean fields (only if not already set)
        if data.get('pool') is None:
            data['pool'] = self.infer_pool(soup, data.get('amenities', []))
        if data.get('beachfront') is None:
            data['beachfront'] = self.infer_beachfront(soup)
        if data.get('staff_included') is None:
            data['staff_included'] = self.infer_staff_included(soup)
        if not data.get('meals_included'):
            data['meals_included'] = self.extract_meals_info(soup)
        
        # Extract pricing (only if not already extracted)
        if not data.get('price_from_per_night'):
            pricing = self.extract_pricing(soup)
            if pricing.get('price_from_per_night'):
                data.update(pricing)
        if not data.get('currency'):
            data['currency'] = 'INR'
        
        # Extract images (add to existing from JSON-LD)
        images = self.scraper.extract_images(soup, listing_url)
        for img in images:
            if img not in data['image_gallery_urls']:
                data['image_gallery_urls'].append(img)
        
        # Set cover image
        if data['image_gallery_urls']:
            data['cover_image_url'] = data['image_gallery_urls'][0]
            # Limit to 20 images
            data['image_gallery_urls'] = data['image_gallery_urls'][:20]
        
        # Extract check-in/check-out times (only if not already set from __NEXT_DATA__)
        if not data.get('check_in_time') or not data.get('check_out_time'):
            text_content = soup.get_text()
            if not data.get('check_in_time'):
                check_in_match = re.search(r'check[-\s]?in[:\s]+(\d{1,2}[:.]?\d{0,2})', text_content, re.IGNORECASE)
                if check_in_match:
                    data['check_in_time'] = check_in_match.group(1).replace('.', ':')
            if not data.get('check_out_time'):
                check_out_match = re.search(r'check[-\s]?out[:\s]+(\d{1,2}[:.]?\d{0,2})', text_content, re.IGNORECASE)
                if check_out_match:
                    data['check_out_time'] = check_out_match.group(1).replace('.', ':')
        
        return data


class LohonoStaysExtractor(BaseExtractor):
    """Extractor for Lohono Stays (lohono.com)"""
    
    def __init__(self, scraper):
        super().__init__(scraper)
        self.supplier_name = "Lohono Stays"
        self.supplier_website = "lohono.com"
        self.base_url = "https://www.lohono.com"
        # Store prices from collection pages (URL -> price)
        self.collection_page_prices = {}
        self.use_playwright = PLAYWRIGHT_AVAILABLE
    
    def extract_listing_urls_with_playwright(self, collection_url: str) -> List[str]:
        """Extract all listing URLs using Playwright to handle infinite scroll"""
        if not PLAYWRIGHT_AVAILABLE:
            logger = logging.getLogger(__name__)
            logger.warning("Playwright not available. Install with: pip install playwright && playwright install")
            return []
        
        urls = []
        temp_prices = {}
        logger = logging.getLogger(__name__)
        
        try:
            with sync_playwright() as p:
                logger.info(f"Using Playwright to extract listings from {collection_url}")
                
                # Launch browser
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(
                    viewport={'width': 1920, 'height': 1080},
                    user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
                )
                page = context.new_page()
                
                # Navigate to collection page
                page.goto(collection_url, wait_until='networkidle', timeout=60000)
                time.sleep(2)  # Wait for initial load
                
                # Get initial count
                page_text = page.content()
                initial_soup = BeautifulSoup(page_text, 'lxml')
                property_count_match = re.search(r'(\d+)\s*(?:properties?|villas?|listings?)\s*(?:found|available)', page_text, re.IGNORECASE)
                expected_count = None
                if property_count_match:
                    try:
                        expected_count = int(property_count_match.group(1))
                        logger.info(f"Page indicates {expected_count} properties available")
                    except:
                        pass
                
                # Scroll to load all listings - more aggressive scrolling
                last_height = page.evaluate("document.body.scrollHeight")
                scroll_attempts = 0
                max_scrolls = 50  # Increase max scrolls
                no_change_count = 0
                last_url_count = 0
                
                logger.info("Scrolling to load all listings...")
                
                while scroll_attempts < max_scrolls:
                    # Scroll down gradually (simulate human scrolling)
                    current_position = 0
                    scroll_increment = 500
                    max_scroll = page.evaluate("document.body.scrollHeight")
                    
                    # Scroll in increments
                    while current_position < max_scroll:
                        page.evaluate(f"window.scrollTo(0, {current_position})")
                        time.sleep(0.5)  # Small delay between scrolls
                        current_position += scroll_increment
                    
                    # Final scroll to bottom
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    time.sleep(3)  # Wait longer for content to load
                    
                    # Check current URL count
                    current_soup = BeautifulSoup(page.content(), 'lxml')
                    current_urls = self._extract_urls_from_soup(current_soup, collection_url)
                    current_url_count = len(current_urls)
                    
                    # Check if new content loaded
                    new_height = page.evaluate("document.body.scrollHeight")
                    
                    if new_height == last_height and current_url_count == last_url_count:
                        no_change_count += 1
                        # If we're close to expected count, be more patient
                        if expected_count and current_url_count >= expected_count * 0.9:  # 90% of expected
                            if no_change_count >= 10:  # Wait longer if we're close
                                logger.info(f"Found {current_url_count}/{expected_count} listings after {scroll_attempts + 1} scrolls.")
                                break
                        elif no_change_count >= 5:  # No change for 5 scrolls, probably done
                            logger.info(f"No more content loading after {scroll_attempts + 1} scrolls. Found {current_url_count} listings.")
                            break
                    else:
                        no_change_count = 0
                        if current_url_count > last_url_count:
                            logger.info(f"Loaded more content: {current_url_count} listings (scroll {scroll_attempts + 1})")
                    
                    last_height = new_height
                    last_url_count = current_url_count
                    scroll_attempts += 1
                    
                    # Check if we have enough listings
                    if expected_count and current_url_count >= expected_count:
                        logger.info(f"Found all {expected_count} listings!")
                        break
                    
                    # Also try clicking "Load More" or similar buttons if they exist
                    try:
                        load_more_selectors = [
                            'button:has-text("Load More")',
                            'button:has-text("Show More")',
                            'a:has-text("Load More")',
                            '[class*="load-more"]',
                            '[class*="show-more"]',
                            'button[aria-label*="more"]'
                        ]
                        for selector in load_more_selectors:
                            try:
                                button = page.query_selector(selector)
                                if button and button.is_visible():
                                    button.click()
                                    time.sleep(3)
                                    logger.info(f"Clicked '{selector}' button")
                                    break
                            except:
                                continue
                    except:
                        pass
                    
                    # Try scrolling up a bit then down again (sometimes triggers more loading)
                    if scroll_attempts % 3 == 0:
                        page.evaluate("window.scrollTo(0, 0)")
                        time.sleep(1)
                        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                        time.sleep(2)
                
                # Extract prices using Playwright's JavaScript evaluation (more reliable)
                # Get all villa cards and their prices directly from the page
                try:
                    # Use Playwright to find prices by examining the page structure
                    # Get all villa links and find prices near each one
                    villa_price_data = page.evaluate("""
                        () => {
                            const results = [];
                            const processedUrls = new Set();
                            
                            // Find all links to villas
                            const links = Array.from(document.querySelectorAll('a[href*="/villas/"]'));
                            
                            links.forEach(link => {
                                try {
                                    let href = link.getAttribute('href') || link.href;
                                    if (!href) return;
                                    
                                    // Normalize URL
                                    if (!href.startsWith('http')) {
                                        href = href.startsWith('/') ? 'https://www.lohono.com' + href : 'https://www.lohono.com/' + href;
                                    }
                                    const cleanUrl = href.split('?')[0].split('#')[0];
                                    
                                    // Skip if not a villa detail page or already processed
                                    const urlParts = cleanUrl.split('/').filter(p => p);
                                    if (urlParts.length < 4 || urlParts[urlParts.length - 2] !== 'goa' && urlParts[urlParts.length - 2] !== 'india') return;
                                    if (processedUrls.has(cleanUrl)) return;
                                    processedUrls.add(cleanUrl);
                                    
                                    // Find the smallest container that has both this link and a price
                                    let current = link;
                                    let bestPrice = null;
                                    let bestDistance = Infinity;
                                    
                                    // Walk up the DOM tree to find price
                                    for (let level = 0; level < 10; level++) {
                                        const parent = current.parentElement;
                                        if (!parent) break;
                                        
                                        const parentText = parent.textContent || '';
                                        
                                        // Look for price patterns in this parent
                                        const priceRegex = /₹\\s*([\\d,]+)\\s*\\/?\\s*night/i;
                                        const match = parentText.match(priceRegex);
                                        
                                        if (match) {
                                            const priceStr = match[1].replace(/,/g, '');
                                            const price = parseFloat(priceStr);
                                            if (price >= 5000 && price <= 500000) {
                                                // Check how many other villa links are in this parent
                                                const otherLinks = parent.querySelectorAll('a[href*="/villas/"]');
                                                if (otherLinks.length <= 3) {  // This parent has few links, likely the right card
                                                    bestPrice = price;
                                                    bestDistance = level;
                                                    break;
                                                } else if (level < bestDistance) {
                                                    // Store as backup
                                                    bestPrice = price;
                                                    bestDistance = level;
                                                }
                                            }
                                        }
                                        
                                        current = parent;
                                    }
                                    
                                    if (bestPrice) {
                                        results.push({url: cleanUrl, price: bestPrice});
                                    }
                                } catch (e) {
                                    // Skip this link
                                }
                            });
                            
                            return results;
                        }
                    """)
                    
                    prices_extracted_js = 0
                    for item in villa_price_data:
                        if item.get('url') and item.get('price'):
                            clean_url = item['url'].split('?')[0].rstrip('/')
                            price_val = float(item['price'])
                            if 5000 <= price_val <= 500000:
                                temp_prices[clean_url] = price_val
                                self.collection_page_prices[clean_url] = price_val
                                prices_extracted_js += 1
                    
                    if prices_extracted_js > 0:
                        logger.info(f"Extracted {prices_extracted_js} prices via JavaScript")
                except Exception as e:
                    logger.debug(f"Error extracting prices via JavaScript: {e}")
                
                # Extract final HTML - wait a bit more for any final loads
                time.sleep(2)
                final_html = page.content()
                soup = BeautifulSoup(final_html, 'lxml')
                
                # Extract URLs from final page using multiple methods
                urls = self._extract_urls_from_soup(soup, collection_url)
                
                # Also try extracting from __NEXT_DATA__ after scrolling (might have more data)
                next_data_script = soup.find('script', id='__NEXT_DATA__')
                if next_data_script and next_data_script.string:
                    try:
                        next_data = json.loads(next_data_script.string)
                        # Recursively search for all listings
                        def find_all_listings_recursive(obj, max_depth=6):
                            results = []
                            if max_depth <= 0:
                                return results
                            if isinstance(obj, dict):
                                for key, value in obj.items():
                                    if isinstance(value, list) and len(value) > 0:
                                        if isinstance(value[0], dict):
                                            item = value[0]
                                            if any(f in item for f in ['slug', 'url', 'id', 'name']):
                                                results.append(value)
                                    if isinstance(value, (dict, list)):
                                        results.extend(find_all_listings_recursive(value, max_depth - 1))
                            elif isinstance(obj, list) and len(obj) > 0:
                                if isinstance(obj[0], dict):
                                    item = obj[0]
                                    if any(f in item for f in ['slug', 'url', 'id', 'name']):
                                        results.append(obj)
                            return results
                        
                        all_listings = find_all_listings_recursive(next_data)
                        if all_listings:
                            largest_list = max(all_listings, key=len)
                            logger.info(f"Found {len(largest_list)} listings in __NEXT_DATA__ after scrolling")
                            
                            for listing in largest_list:
                                if isinstance(listing, dict):
                                    villa_url = (listing.get('url') or 
                                               listing.get('slug') or 
                                               listing.get('link') or
                                               listing.get('path'))
                                    if villa_url:
                                        if not villa_url.startswith('http'):
                                            if '/india/' in collection_url:
                                                parts = collection_url.split('/india/')
                                                if len(parts) > 1:
                                                    location = parts[1].split('?')[0].split('/')[0]
                                                    villa_url = f"{self.base_url}/villas/india/{location}/{villa_url}"
                                            elif '/maldives/' in collection_url:
                                                villa_url = f"{self.base_url}/villas/maldives/{villa_url}"
                                            elif '/indonesia/' in collection_url or '/bali/' in collection_url:
                                                villa_url = f"{self.base_url}/villas/indonesia/bali/{villa_url}"
                                            elif '/thailand/' in collection_url or '/phuket/' in collection_url:
                                                villa_url = f"{self.base_url}/villas/thailand/phuket/{villa_url}"
                                            else:
                                                villa_url = self.scraper.normalize_url(villa_url, self.base_url)
                                        
                                        clean_url = villa_url.split('?')[0]
                                        if clean_url not in urls and '/villas/' in clean_url:
                                            urls.append(clean_url)
                                        
                                        # Also extract price from this listing
                                        price = (listing.get('price') or 
                                                listing.get('base_price') or
                                                listing.get('price_per_night') or
                                                listing.get('starting_price') or
                                                listing.get('nightly_price') or
                                                listing.get('rate'))
                                        if price:
                                            try:
                                                price_val = float(price)
                                                if 5000 <= price_val <= 500000:
                                                    temp_prices[clean_url] = price_val
                                                    self.collection_page_prices[clean_url] = price_val
                                            except:
                                                pass
                    except:
                        pass
                
                # Extract prices from __NEXT_DATA__ (more reliable) - check multiple locations
                next_data_script = soup.find('script', id='__NEXT_DATA__')
                if next_data_script and next_data_script.string:
                    try:
                        next_data = json.loads(next_data_script.string)
                        page_props = next_data.get('props', {}).get('pageProps', {})
                        
                        # Find listings with prices - try multiple paths
                        listings = (page_props.get('listings') or 
                                  page_props.get('villas') or 
                                  page_props.get('properties') or
                                  page_props.get('data', {}).get('listings') or
                                  page_props.get('data', {}).get('villas') or
                                  page_props.get('initialProps', {}).get('listings') or
                                  page_props.get('initialProps', {}).get('villas'))
                        
                        # If not found, use the same recursive search we used for URLs
                        if not listings or (isinstance(listings, list) and len(listings) < 20):
                            def find_listings_with_prices(obj, max_depth=6):
                                results = []
                                if max_depth <= 0:
                                    return results
                                if isinstance(obj, dict):
                                    for key, value in obj.items():
                                        if isinstance(value, list) and len(value) > 0:
                                            if isinstance(value[0], dict):
                                                item = value[0]
                                                if any(f in item for f in ['slug', 'url', 'id', 'name', 'price']):
                                                    results.append(value)
                                        if isinstance(value, (dict, list)):
                                            results.extend(find_listings_with_prices(value, max_depth - 1))
                                elif isinstance(obj, list) and len(obj) > 0:
                                    if isinstance(obj[0], dict):
                                        item = obj[0]
                                        if any(f in item for f in ['slug', 'url', 'id', 'name', 'price']):
                                            results.append(obj)
                                return results
                            
                            all_listings = find_listings_with_prices(next_data)
                            if all_listings:
                                # Use the largest list
                                listings = max(all_listings, key=len)
                        
                        if listings and isinstance(listings, list):
                            prices_extracted = 0
                            for listing in listings:
                                if isinstance(listing, dict):
                                    # Get URL
                                    villa_url = (listing.get('url') or 
                                               listing.get('slug') or 
                                               listing.get('link') or
                                               listing.get('path'))
                                    if villa_url:
                                        if not villa_url.startswith('http'):
                                            if '/india/' in collection_url:
                                                parts = collection_url.split('/india/')
                                                if len(parts) > 1:
                                                    location = parts[1].split('?')[0].split('/')[0]
                                                    villa_url = f"{self.base_url}/villas/india/{location}/{villa_url}"
                                            elif '/maldives/' in collection_url:
                                                villa_url = f"{self.base_url}/villas/maldives/{villa_url}"
                                            elif '/indonesia/' in collection_url or '/bali/' in collection_url:
                                                villa_url = f"{self.base_url}/villas/indonesia/bali/{villa_url}"
                                            elif '/thailand/' in collection_url or '/phuket/' in collection_url:
                                                villa_url = f"{self.base_url}/villas/thailand/phuket/{villa_url}"
                                            else:
                                                villa_url = self.scraper.normalize_url(villa_url, self.base_url)
                                        
                                        clean_url = villa_url.split('?')[0]
                                        
                                        # Get price from listing data - try multiple fields
                                        price = (listing.get('price') or 
                                                listing.get('base_price') or
                                                listing.get('price_per_night') or
                                                listing.get('starting_price') or
                                                listing.get('nightly_price') or
                                                listing.get('rate') or
                                                listing.get('min_price') or
                                                listing.get('max_price'))
                                        
                                        # Also check nested pricing object
                                        if not price and isinstance(listing.get('pricing'), dict):
                                            pricing = listing.get('pricing')
                                            price = (pricing.get('price') or 
                                                    pricing.get('base_price') or
                                                    pricing.get('starting_price') or
                                                    pricing.get('nightly_price'))
                                        
                                        if price:
                                            try:
                                                price_val = float(price)
                                                if 5000 <= price_val <= 500000:
                                                    temp_prices[clean_url] = price_val
                                                    self.collection_page_prices[clean_url] = price_val
                                                    prices_extracted += 1
                                            except:
                                                pass
                            
                            if prices_extracted > 0:
                                logger.info(f"Extracted {prices_extracted} prices from __NEXT_DATA__")
                    except Exception as e:
                        logger.debug(f"Error extracting prices from __NEXT_DATA__: {e}")
                
                # Also extract prices from HTML cards (fallback)
                villa_cards = []
                card_selectors = [
                    '[class*="villa-card"]',
                    '[class*="property-card"]',
                    '[class*="listing-card"]',
                    'article',
                    '[class*="card"]'
                ]
                
                for selector in card_selectors:
                    try:
                        cards = soup.select(selector)
                        for card in cards:
                            villa_link = card.find('a', href=re.compile(r'/villas/.*/.*/.*'))
                            if villa_link:
                                villa_cards.append((card, villa_link))
                    except:
                        continue
                
                # Extract prices from HTML - find specific card for each villa
                # Method: Find the smallest container that contains both the link and a price
                page_text = soup.get_text()
                
                for villa_url in urls[:100]:  # Limit to first 100 to avoid too much processing
                    clean_url = villa_url.split('?')[0]
                    
                    # Skip if we already have price
                    if clean_url in temp_prices:
                        continue
                    
                    # Find the link element for this URL
                    slug = clean_url.split('/')[-1]
                    # Try to find link with exact href match first
                    link_elem = soup.find('a', href=re.compile(re.escape(slug), re.I))
                    
                    if link_elem:
                        # Find the smallest container that has both the link and a price
                        # Start from the link and go up the DOM tree
                        current = link_elem
                        best_price = None
                        best_parent = None
                        
                        for level in range(1, 8):  # Check up to 8 levels up
                            parent = current.find_parent(['div', 'article', 'section', 'li', 'a'])
                            if not parent:
                                break
                            
                            parent_text = parent.get_text()
                            
                            # Check if this parent contains a price pattern
                            price_patterns = [
                                r'₹\s*([\d,]+)\s*/?\s*night\s*(?:excluding|excl\.?)?\s*(?:taxes|tax)?',
                                r'₹\s*([\d,]+)\s*(?:per\s+night|/night|pn)',
                            ]
                            
                            for pattern in price_patterns:
                                matches = list(re.finditer(pattern, parent_text, re.IGNORECASE))
                                if matches:
                                    # Use the match closest to our link
                                    try:
                                        price_str = matches[0].group(1).replace(',', '')
                                        price_val = float(price_str)
                                        if 5000 <= price_val <= 500000:
                                            # Check if this parent only has one villa link (more specific)
                                            links_in_parent = parent.find_all('a', href=re.compile(r'/villas/'))
                                            if len(links_in_parent) <= 2:  # Should have our link and maybe one more
                                                best_price = price_val
                                                best_parent = parent
                                                break
                                    except:
                                        continue
                            
                            if best_price:
                                break
                            
                            current = parent
                        
                        if best_price:
                            temp_prices[clean_url] = best_price
                            self.collection_page_prices[clean_url] = best_price
                
                # Also try extracting from cards if we have them
                for card, link in villa_cards:
                    href = link.get('href', '')
                    if not href:
                        continue
                    
                    full_url = self.scraper.normalize_url(href, self.base_url)
                    if full_url == collection_url:
                        continue
                    
                    path_parts = [p for p in full_url.replace(self.base_url, '').split('/') if p]
                    if len(path_parts) < 4:
                        continue
                    
                    clean_url = full_url.split('?')[0]
                    
                    # Skip if we already have price for this URL
                    if clean_url in temp_prices:
                        continue
                    
                    # Extract price from card
                    card_text = card.get_text()
                    price_elements = card.find_all(string=re.compile(r'₹\s*[\d,]+', re.I))
                    
                    price = None
                    for elem in price_elements:
                        if isinstance(elem, str):
                            text = elem
                        else:
                            text = elem.get_text()
                        
                        price_patterns = [
                            r'₹\s*([\d,]+)\s*/?\s*night\s*(?:excluding|excl\.?)?\s*(?:taxes|tax)?',
                            r'₹\s*([\d,]+)\s*(?:per\s+night|/night|pn)',
                        ]
                        
                        for pattern in price_patterns:
                            match = re.search(pattern, text, re.IGNORECASE)
                            if match:
                                try:
                                    price_str = match.group(1).replace(',', '')
                                    price_val = float(price_str)
                                    if 5000 <= price_val <= 500000:
                                        price = price_val
                                        break
                                except:
                                    continue
                        if price:
                            break
                    
                    if price:
                        temp_prices[clean_url] = price
                        self.collection_page_prices[clean_url] = price
                
                logger.info(f"Extracted {len(temp_prices)} prices from collection page")
                if temp_prices:
                    logger.debug(f"Sample prices: {list(temp_prices.items())[:3]}")
                
                browser.close()
                
                logger.info(f"Playwright extraction complete: {len(urls)} URLs found, {len(temp_prices)} prices extracted")
                if expected_count and len(urls) < expected_count:
                    logger.warning(f"Still only found {len(urls)}/{expected_count} listings")
                
                # Store prices for later use
                for url, price in temp_prices.items():
                    self.collection_page_prices[url] = price
                
        except Exception as e:
            logger.error(f"Error using Playwright: {e}")
            logger.info("Falling back to regular extraction...")
            return []
        
        return list(set(urls))
    
    def extract_listing_urls(self, collection_url: str) -> List[str]:
        """Extract all listing URLs from Lohono collection page"""
        # Try Playwright first if available (handles infinite scroll)
        if self.use_playwright:
            try:
                playwright_urls = self.extract_listing_urls_with_playwright(collection_url)
                if playwright_urls and len(playwright_urls) > 10:  # If we got more than 10, use it
                    logger = logging.getLogger(__name__)
                    logger.info(f"Playwright extracted {len(playwright_urls)} URLs")
                    return playwright_urls
            except Exception as e:
                logger = logging.getLogger(__name__)
                logger.warning(f"Playwright extraction failed: {e}. Falling back to regular extraction.")
        
        # Fallback to regular extraction
        urls = []
        # Clear prices for this collection page to avoid mixing prices from different pages
        # We'll rebuild it for this specific collection
        temp_prices = {}
        expected_count = None  # Track expected property count from page
        soup = self.scraper.fetch_page(collection_url)
        if not soup:
            return urls
        
        # Check how many properties the page says it has
        page_text = soup.get_text()
        property_count_match = re.search(r'(\d+)\s*(?:properties?|villas?|listings?)\s*(?:found|available)', page_text, re.IGNORECASE)
        if property_count_match:
            try:
                expected_count = int(property_count_match.group(1))
                logger = logging.getLogger(__name__)
                logger.debug(f"Page indicates {expected_count} properties available")
            except:
                pass
        
        # Lohono uses Next.js - check for __NEXT_DATA__ script
        next_data_script = soup.find('script', id='__NEXT_DATA__')
        if next_data_script and next_data_script.string:
            try:
                next_data = json.loads(next_data_script.string)
                # Try to find villa URLs in the page props
                page_props = next_data.get('props', {}).get('pageProps', {})
                
                # Check for listings in various possible locations
                listings = (page_props.get('listings') or 
                          page_props.get('villas') or 
                          page_props.get('properties') or
                          page_props.get('data', {}).get('listings') or
                          page_props.get('data', {}).get('villas') or
                          page_props.get('initialProps', {}).get('listings') or
                          page_props.get('initialProps', {}).get('villas'))
                
                # Also check deeper in the structure - search entire next_data
                if not listings or (isinstance(listings, list) and len(listings) < expected_count if expected_count else 20):
                    # Try to find all arrays that might contain listings
                    def find_listings_recursive(obj, path="", max_depth=6, visited=None):
                        """Recursively search for arrays that look like listings"""
                        if visited is None:
                            visited = set()
                        if max_depth <= 0 or id(obj) in visited:
                            return []
                        visited.add(id(obj))
                        results = []
                        if isinstance(obj, dict):
                            for key, value in obj.items():
                                key_lower = key.lower()
                                # Check if this key suggests listings
                                if any(term in key_lower for term in ['listing', 'villa', 'property', 'item', 'result', 'data', 'content', 'array']):
                                    if isinstance(value, list) and len(value) > 0:
                                        # Check if items look like listings (have url, slug, etc.)
                                        if isinstance(value[0], dict):
                                            item = value[0]
                                            # Check for common listing fields
                                            has_listing_fields = any(field in item for field in ['url', 'slug', 'link', 'path', 'id', 'name', 'title', 'villa_name', 'property_name'])
                                            # Check for common listing structure
                                            has_listing_structure = any(field in item for field in ['bedrooms', 'bathrooms', 'guests', 'price', 'location', 'city', 'state'])
                                            if has_listing_fields or has_listing_structure:
                                                results.append((len(value), value))
                                if isinstance(value, (dict, list)):
                                    results.extend(find_listings_recursive(value, f"{path}.{key}", max_depth - 1, visited))
                        elif isinstance(obj, list) and len(obj) > 0:
                            if isinstance(obj[0], dict):
                                item = obj[0]
                                has_listing_fields = any(field in item for field in ['url', 'slug', 'link', 'path', 'id', 'name', 'title'])
                                has_listing_structure = any(field in item for field in ['bedrooms', 'bathrooms', 'guests', 'price'])
                                if has_listing_fields or has_listing_structure:
                                    results.append((len(obj), obj))
                        return results
                    
                    # Search in the entire next_data, not just page_props
                    all_potential_listings = find_listings_recursive(next_data)
                    if all_potential_listings:
                        # Use the largest list (likely the main listings)
                        largest_list = max(all_potential_listings, key=lambda x: x[0])
                        if largest_list[0] > (len(listings) if listings else 0):
                            listings = largest_list[1]
                            logger = logging.getLogger(__name__)
                            logger.info(f"Found {len(listings)} listings via recursive search (was {len(listings) if isinstance(listings, list) else 0})")
                
                if listings and isinstance(listings, list):
                    logger = logging.getLogger(__name__)
                    logger.debug(f"Found {len(listings)} listings in __NEXT_DATA__")
                    
                    for listing in listings:
                        if isinstance(listing, dict):
                            # Try various URL fields
                            villa_url = (listing.get('url') or 
                                       listing.get('slug') or 
                                       listing.get('link') or
                                       listing.get('path') or
                                       listing.get('href'))
                            
                            # If we have a slug, construct the full URL
                            if villa_url and not villa_url.startswith('http'):
                                # Extract location from collection_url
                                if '/india/' in collection_url:
                                    parts = collection_url.split('/india/')
                                    if len(parts) > 1:
                                        location = parts[1].split('?')[0].split('/')[0]
                                        villa_url = f"{self.base_url}/villas/india/{location}/{villa_url}"
                                    else:
                                        villa_url = self.scraper.normalize_url(villa_url, self.base_url)
                                elif '/maldives/' in collection_url:
                                    villa_url = f"{self.base_url}/villas/maldives/{villa_url}"
                                elif '/indonesia/' in collection_url or '/bali/' in collection_url:
                                    villa_url = f"{self.base_url}/villas/indonesia/bali/{villa_url}"
                                elif '/thailand/' in collection_url or '/phuket/' in collection_url:
                                    villa_url = f"{self.base_url}/villas/thailand/phuket/{villa_url}"
                                else:
                                    villa_url = self.scraper.normalize_url(villa_url, self.base_url)
                            
                            if villa_url and '/villas/' in villa_url:
                                # Remove query params for consistency
                                clean_url = villa_url.split('?')[0]
                                if clean_url not in urls:
                                    urls.append(clean_url)
            except Exception as e:
                logger = logging.getLogger(__name__)
                logger.debug(f"Could not parse __NEXT_DATA__: {e}")
        
        # Fallback: Extract from HTML links
        # Lohono villa URLs typically follow pattern: /villas/india/goa/[villa-slug]
        link_patterns = [
            'a[href*="/villas/"]',
            'a[href*="/villa/"]',
            '.villa-card a',
            '.property-card a',
            '.listing-card a',
            '[class*="villa"] a',
            '[class*="property"] a'
        ]
        
        for pattern in link_patterns:
            try:
                links = soup.select(pattern)
                for link in links:
                    href = link.get('href', '')
                    if href:
                        # Filter for actual villa pages (not collection pages)
                        if '/villas/' in href and href.count('/') >= 4:  # /villas/india/goa/[slug]
                            full_url = self.scraper.normalize_url(href, self.base_url)
                            # Make sure it's not a collection page
                            if full_url not in urls and 'villas/india/' in full_url:
                                urls.append(full_url)
                                
                                # Extract price from the card
                                parent = link.find_parent(['div', 'article', 'section', 'li'])
                                if parent:
                                    card_text = parent.get_text()
                                    price_match = re.search(r'₹\s*([\d,]+)\s*/?\s*night', card_text, re.IGNORECASE)
                                    if price_match:
                                        try:
                                            price_str = price_match.group(1).replace(',', '')
                                            price = float(price_str)
                                            if 5000 <= price <= 500000:
                                                clean_url = full_url.split('?')[0]
                                                self.collection_page_prices[clean_url] = price
                                        except:
                                            pass
            except:
                continue
        
        # Also check all links for villa patterns and extract prices
        # First, find all villa cards/containers, then extract URL and price from each
        villa_cards = []
        
        # Try to find villa card containers
        card_selectors = [
            '[class*="villa-card"]',
            '[class*="property-card"]',
            '[class*="listing-card"]',
            'article',
            '[class*="card"]'
        ]
        
        for selector in card_selectors:
            try:
                cards = soup.select(selector)
                for card in cards:
                    # Check if this card contains a villa link
                    villa_link = card.find('a', href=re.compile(r'/villas/.*/.*/.*'))
                    if villa_link:
                        villa_cards.append((card, villa_link))
            except:
                continue
        
        # If no cards found with selectors, find links and their parent containers
        if not villa_cards:
            for link in soup.find_all('a', href=True):
                href = link.get('href', '')
                if href and '/villas/' in href and href.count('/') >= 4:
                    # Find the card/container for this link
                    card = link.find_parent(['div', 'article', 'section', 'li'])
                    if card:
                        villa_cards.append((card, link))
        
        # Extract URL and price from each villa card
        for card, link in villa_cards:
            href = link.get('href', '')
            if not href:
                continue
                
            full_url = self.scraper.normalize_url(href, self.base_url)
            if full_url == collection_url:
                continue
                
            # Make sure it's a villa detail page
            path_parts = [p for p in full_url.replace(self.base_url, '').split('/') if p]
            if len(path_parts) < 4:  # Not a villa detail page
                continue
            
            # Clean URL for matching (remove query params)
            clean_url = full_url.split('?')[0]
            
            # Only add to URLs if not already there
            if clean_url not in [u.split('?')[0] for u in urls]:
                urls.append(full_url)
            
            # Extract price from THIS specific card only
            # First, try to find price elements within this card
            price_found = False
            price = None
            
            # Look for price in specific elements within the card
            price_elements = card.find_all(string=re.compile(r'₹\s*[\d,]+', re.I))
            if not price_elements:
                # Try to find price in spans, divs, or other elements
                price_elements = card.find_all(['span', 'div', 'p', 'strong', 'b'], string=re.compile(r'₹\s*[\d,]+', re.I))
            
            # Extract prices from found elements
            found_prices = []
            for elem in price_elements:
                if isinstance(elem, str):
                    text = elem
                else:
                    text = elem.get_text()
                
                # Look for price pattern: ₹ X,XXX/ night excluding taxes
                price_patterns = [
                    r'₹\s*([\d,]+)\s*/?\s*night\s*(?:excluding|excl\.?)?\s*(?:taxes|tax)?',
                    r'₹\s*([\d,]+)\s*(?:per\s+night|/night|pn)',
                    r'₹\s*([\d,]+)'
                ]
                
                for pattern in price_patterns:
                    match = re.search(pattern, text, re.IGNORECASE)
                    if match:
                        try:
                            price_str = match.group(1).replace(',', '')
                            price_val = float(price_str)
                            if 5000 <= price_val <= 500000:
                                found_prices.append(price_val)
                                break
                        except:
                            continue
            
            # If we found prices, use the one that appears most relevant
            # Usually the first one or the one in a price-specific element
            if found_prices:
                # Remove duplicates and use the most common price (or first if all different)
                if len(set(found_prices)) == 1:
                    price = found_prices[0]
                else:
                    # If multiple different prices, use the smallest (usually base price)
                    price = min(found_prices)
                price_found = True
            
            # If still no price, try extracting from card text but be more careful
            if not price_found:
                card_text = card.get_text()
                # Look for price pattern, but make sure it's not from nested cards
                price_patterns = [
                    r'₹\s*([\d,]+)\s*/?\s*night\s*(?:excluding|excl\.?)?\s*(?:taxes|tax)?',
                    r'₹\s*([\d,]+)\s*(?:per\s+night|/night|pn)',
                ]
                
                for pattern in price_patterns:
                    matches = list(re.finditer(pattern, card_text, re.IGNORECASE))
                    if matches:
                        # Use the first match
                        try:
                            price_str = matches[0].group(1).replace(',', '')
                            price_val = float(price_str)
                            if 5000 <= price_val <= 500000:
                                price = price_val
                                price_found = True
                                break
                        except:
                            continue
            
            # Store the price if found
            if price_found and price:
                temp_prices[clean_url] = price
                self.collection_page_prices[clean_url] = price
        
        # Also try to extract prices from __NEXT_DATA__ if available (more reliable)
        if next_data_script and next_data_script.string:
            try:
                next_data = json.loads(next_data_script.string)
                page_props = next_data.get('props', {}).get('pageProps', {})
                
                # Try multiple paths to find listings
                listings = (page_props.get('listings') or 
                          page_props.get('villas') or 
                          page_props.get('properties') or
                          page_props.get('data', {}).get('listings') or
                          page_props.get('data', {}).get('villas') or
                          page_props.get('initialProps', {}).get('listings') or
                          page_props.get('initialProps', {}).get('villas'))
                
                if listings and isinstance(listings, list):
                    for listing in listings:
                        if isinstance(listing, dict):
                            # Get URL - try multiple fields
                            villa_url = (listing.get('url') or 
                                       listing.get('slug') or 
                                       listing.get('link') or
                                       listing.get('path') or
                                       listing.get('href') or
                                       listing.get('id'))
                            
                            # If slug, construct full URL
                            if villa_url and not villa_url.startswith('http'):
                                if '/' in villa_url:
                                    villa_url = self.scraper.normalize_url(villa_url, self.base_url)
                                else:
                                    # It's just a slug, construct the URL
                                    # Extract location from collection_url
                                    if '/india/' in collection_url:
                                        parts = collection_url.split('/india/')
                                        if len(parts) > 1:
                                            location = parts[1].split('?')[0].split('/')[0]
                                            villa_url = f"{self.base_url}/villas/india/{location}/{villa_url}"
                                        else:
                                            villa_url = self.scraper.normalize_url(f"/villas/{villa_url}", self.base_url)
                                    else:
                                        villa_url = self.scraper.normalize_url(f"/villas/{villa_url}", self.base_url)
                            
                            if villa_url:
                                clean_url = villa_url.split('?')[0]
                                
                                # Get price from listing data - try multiple fields
                                price = (listing.get('price') or 
                                        listing.get('base_price') or
                                        listing.get('price_per_night') or
                                        listing.get('starting_price') or
                                        listing.get('nightly_price') or
                                        listing.get('rate') or
                                        listing.get('pricing', {}).get('price') if isinstance(listing.get('pricing'), dict) else None or
                                        listing.get('pricing', {}).get('base_price') if isinstance(listing.get('pricing'), dict) else None)
                                
                                if price:
                                    try:
                                        price_val = float(price)
                                        if 5000 <= price_val <= 500000:
                                            temp_prices[clean_url] = price_val
                                            self.collection_page_prices[clean_url] = price_val
                                    except:
                                        pass
                                
                                # Also try to match by slug if URL didn't match
                                listing_slug = listing.get('slug') or listing.get('id')
                                if listing_slug and not clean_url in temp_prices:
                                    # Try to find matching URL by slug
                                    for url in urls:
                                        url_slug = url.split('/')[-1].split('?')[0]
                                        if url_slug == listing_slug:
                                            clean_url_match = url.split('?')[0]
                                            if price:
                                                try:
                                                    price_val = float(price)
                                                    if 5000 <= price_val <= 500000:
                                                        temp_prices[clean_url_match] = price_val
                                                        self.collection_page_prices[clean_url_match] = price_val
                                                except:
                                                    pass
                                            break
            except Exception as e:
                logger = logging.getLogger(__name__)
                logger.debug(f"Error extracting prices from __NEXT_DATA__: {e}")
        
        # Check for pagination or "Load More" - try to get all pages
        # Look for pagination links
        pagination_links = soup.find_all('a', href=re.compile(r'page|pagination|load', re.I))
        page_numbers = []
        for link in pagination_links:
            href = link.get('href', '')
            # Try to extract page number
            page_match = re.search(r'page[=_]?(\d+)', href, re.I)
            if page_match:
                try:
                    page_num = int(page_match.group(1))
                    if page_num not in page_numbers:
                        page_numbers.append(page_num)
                except:
                    pass
        
        # Also check for "Load More" or "Show More" buttons
        load_more = soup.find(string=re.compile(r'load\s+more|show\s+more|view\s+all', re.I))
        
        # If we found pagination, try to fetch additional pages
        if page_numbers:
            max_page = max(page_numbers)
            logger = logging.getLogger(__name__)
            logger.info(f"Found pagination: {max_page} pages detected")
            
            # Try to fetch additional pages (limit to reasonable number)
            for page in range(2, min(max_page + 1, 10)):  # Limit to 10 pages max
                try:
                    # Construct paginated URL
                    if '?' in collection_url:
                        paginated_url = f"{collection_url}&page={page}"
                    else:
                        paginated_url = f"{collection_url}?page={page}"
                    
                    logger.debug(f"Fetching page {page}: {paginated_url}")
                    page_soup = self.scraper.fetch_page(paginated_url)
                    if page_soup:
                        # Extract URLs from this page
                        page_urls = self._extract_urls_from_soup(page_soup, collection_url)
                        for url in page_urls:
                            if url not in urls:
                                urls.append(url)
                except Exception as e:
                    logger.debug(f"Error fetching page {page}: {e}")
                    break
        
        # If we're missing listings, try sitemap
        if expected_count and len(urls) < expected_count:
            logger = logging.getLogger(__name__)
            logger.info(f"Only found {len(urls)}/{expected_count} listings. Trying sitemap...")
            
            # Try sitemap
            sitemap_urls = [
                f"{self.base_url}/sitemap.xml",
                f"{self.base_url}/sitemap-villas.xml",
                f"{self.base_url}/villas-sitemap.xml",
            ]
            
            for sitemap_url in sitemap_urls:
                try:
                    if not self.scraper.robots_checker.can_fetch(sitemap_url):
                        continue
                    
                    response = self.scraper.session.get(sitemap_url, timeout=30)
                    if response.status_code == 200:
                        # Try to parse as XML
                        try:
                            import xml.etree.ElementTree as ET
                            root = ET.fromstring(response.content)
                            namespaces = {'ns': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
                            locs = root.findall('.//ns:loc', namespaces)
                            if not locs:
                                locs = root.findall('.//loc')
                            
                            for loc in locs:
                                url_text = loc.text if hasattr(loc, 'text') else str(loc)
                                if url_text and '/villas/' in url_text and url_text.count('/') >= 4:
                                    if url_text not in urls:
                                        urls.append(url_text)
                            
                            if len(urls) >= expected_count:
                                logger.info(f"Found {len(urls)} listings via sitemap")
                                break
                        except:
                            # Not valid XML, try regex
                            villa_urls = re.findall(r'https://www\.lohono\.com/villas/[^\s<>"\']+', response.text)
                            for villa_url in villa_urls:
                                if villa_url.count('/') >= 4 and villa_url not in urls:
                                    urls.append(villa_url)
                except:
                    continue
        
        # Log prices extracted for debugging
        logger = logging.getLogger(__name__)
        if temp_prices:
            logger.debug(f"Extracted {len(temp_prices)} prices from {collection_url}")
        
        # Warn if we're missing listings
        unique_urls = list(set(urls))
        if expected_count and len(unique_urls) < expected_count:
            logger.warning(f"Only found {len(unique_urls)}/{expected_count} listings.")
            logger.warning(f"NOTE: Lohono uses infinite scroll - only first ~10 listings are in initial HTML.")
            logger.warning(f"For complete extraction, consider using Selenium/Playwright to scroll and load all listings.")
            logger.warning(f"Current extraction will get visible listings only.")
        
        return unique_urls  # Deduplicate
    
    def _extract_urls_from_soup(self, soup: BeautifulSoup, collection_url: str) -> List[str]:
        """Helper method to extract URLs from a soup object"""
        urls = []
        seen_urls = set()
        
        # First, try to extract from __NEXT_DATA__ (more reliable)
        next_data_script = soup.find('script', id='__NEXT_DATA__')
        if next_data_script and next_data_script.string:
            try:
                next_data = json.loads(next_data_script.string)
                page_props = next_data.get('props', {}).get('pageProps', {})
                
                listings = (page_props.get('listings') or 
                          page_props.get('villas') or 
                          page_props.get('properties') or
                          page_props.get('data', {}).get('listings') or
                          page_props.get('data', {}).get('villas'))
                
                if listings and isinstance(listings, list):
                    for listing in listings:
                        if isinstance(listing, dict):
                            villa_url = (listing.get('url') or 
                                       listing.get('slug') or 
                                       listing.get('link') or
                                       listing.get('path'))
                            if villa_url:
                                if not villa_url.startswith('http'):
                                    # Construct full URL
                                    if '/india/' in collection_url:
                                        parts = collection_url.split('/india/')
                                        if len(parts) > 1:
                                            location = parts[1].split('?')[0].split('/')[0]
                                            villa_url = f"{self.base_url}/villas/india/{location}/{villa_url}"
                                    elif '/maldives/' in collection_url:
                                        villa_url = f"{self.base_url}/villas/maldives/{villa_url}"
                                    elif '/indonesia/' in collection_url or '/bali/' in collection_url:
                                        villa_url = f"{self.base_url}/villas/indonesia/bali/{villa_url}"
                                    elif '/thailand/' in collection_url or '/phuket/' in collection_url:
                                        villa_url = f"{self.base_url}/villas/thailand/phuket/{villa_url}"
                                    else:
                                        villa_url = self.scraper.normalize_url(villa_url, self.base_url)
                                
                                clean_url = villa_url.split('?')[0]
                                if clean_url not in seen_urls and '/villas/' in clean_url:
                                    seen_urls.add(clean_url)
                                    urls.append(clean_url)
            except:
                pass
        
        # Also extract from HTML links
        for link in soup.find_all('a', href=True):
            href = link.get('href', '')
            if href:
                if '/villas/' in href and href.count('/') >= 4:
                    full_url = self.scraper.normalize_url(href, self.base_url)
                    clean_url = full_url.split('?')[0]
                    if clean_url != collection_url and clean_url not in seen_urls:
                        path_parts = [p for p in clean_url.replace(self.base_url, '').split('/') if p]
                        if len(path_parts) >= 4:
                            seen_urls.add(clean_url)
                            urls.append(clean_url)
        
        return urls
    
    def extract_property_data(self, listing_url: str) -> Optional[Dict]:
        """Extract property data from Lohono listing page"""
        soup = self.scraper.fetch_page(listing_url)
        if not soup:
            return None
        
        data = self.create_base_property(listing_url)
        
        # Lohono uses Next.js - extract data from __NEXT_DATA__ script tag
        next_data_script = soup.find('script', id='__NEXT_DATA__')
        property_data = None
        
        if next_data_script and next_data_script.string:
            try:
                next_data = json.loads(next_data_script.string)
                page_props = next_data.get('props', {}).get('pageProps', {})
                
                # Try various paths to find property data
                property_data = (page_props.get('property') or 
                               page_props.get('villa') or
                               page_props.get('listing') or
                               page_props.get('data', {}).get('property') or
                               page_props.get('data', {}).get('villa'))
                
                # Also try to find property data in other locations
                if not property_data:
                    # Try looking in buildId or other locations
                    property_data = (next_data.get('props', {}).get('initialState', {}) or
                                   next_data.get('query', {}) or
                                   page_props.get('initialProps', {}))
                
                if property_data and isinstance(property_data, dict):
                    # Extract basic property info
                    # Title
                    if not data['title']:
                        data['title'] = (property_data.get('name') or 
                                        property_data.get('title') or
                                        property_data.get('villa_name') or
                                        property_data.get('property_name') or
                                        property_data.get('propertyName'))
                    
                    # Location
                    location_data = property_data.get('location', {})
                    if isinstance(location_data, dict):
                        if location_data.get('city'):
                            data['city_or_area'] = location_data['city'].title()
                        if location_data.get('state') or location_data.get('region'):
                            data['region'] = (location_data.get('state') or location_data.get('region')).title()
                        if location_data.get('address'):
                            data['exact_address'] = location_data['address']
                    
                    # If location not in nested object, check top level
                    if not data['city_or_area']:
                        data['city_or_area'] = property_data.get('city')
                    if not data['region']:
                        data['region'] = property_data.get('state') or property_data.get('region')
                    
                    country = property_data.get('country', 'India')
                    # Normalize country code to full name
                    if country == 'IN' or country == 'IND':
                        country = 'India'
                    data['country'] = country
                    
                    # Property specs
                    if property_data.get('max_guests') or property_data.get('guests'):
                        data['max_guests'] = int(property_data.get('max_guests') or property_data.get('guests'))
                    
                    if property_data.get('bedrooms') or property_data.get('bedrooms_count'):
                        data['bedrooms'] = int(property_data.get('bedrooms') or property_data.get('bedrooms_count'))
                    
                    if property_data.get('bathrooms') or property_data.get('bathrooms_count') or property_data.get('baths'):
                        data['bathrooms'] = int(property_data.get('bathrooms') or property_data.get('bathrooms_count') or property_data.get('baths'))
                    
                    # Coordinates
                    if property_data.get('latitude'):
                        try:
                            data['latitude'] = float(property_data['latitude'])
                        except:
                            pass
                    if property_data.get('longitude'):
                        try:
                            data['longitude'] = float(property_data['longitude'])
                        except:
                            pass
                    
                    # Description - extract full description with all sections
                    if property_data.get('description'):
                        desc = property_data['description']
                        if isinstance(desc, str):
                            data['short_description'] = desc[:500]
                            data['full_description_html'] = f'<p>{desc}</p>'
                    
                    # Extract detailed description sections
                    if property_data.get('full_description') or property_data.get('description_html'):
                        full_desc = property_data.get('full_description') or property_data.get('description_html')
                        if isinstance(full_desc, str) and len(full_desc) > 100:
                            data['full_description_html'] = full_desc
                            # Extract short description from first paragraph
                            if not data.get('short_description'):
                                # Remove HTML tags for short description
                                text_only = re.sub(r'<[^>]+>', '', full_desc)
                                data['short_description'] = text_only[:500]
                    
                    # Pricing
                    pricing_data = property_data.get('pricing', {})
                    if isinstance(pricing_data, dict):
                        if pricing_data.get('price') or pricing_data.get('base_price'):
                            try:
                                price = float(pricing_data.get('price') or pricing_data.get('base_price'))
                                data['price_from_per_night'] = price
                                data['currency'] = pricing_data.get('currency', 'INR')
                            except:
                                pass
                    
                    # If pricing not in nested object, check top level
                    if not data.get('price_from_per_night') and property_data.get('price'):
                        try:
                            data['price_from_per_night'] = float(property_data['price'])
                            data['currency'] = property_data.get('currency', 'INR')
                        except:
                            pass
                    
                    # Minimum stay
                    if property_data.get('minimum_stay') or property_data.get('min_nights'):
                        data['minimum_stay_nights'] = int(property_data.get('minimum_stay') or property_data.get('min_nights'))
                    
                    # Amenities - extract with details (pricing, etc.)
                    amenities_list = property_data.get('amenities', [])
                    if isinstance(amenities_list, list):
                        data['amenities'] = []
                        for amenity in amenities_list:
                            if isinstance(amenity, dict):
                                amenity_name = amenity.get('name') or amenity.get('title') or amenity.get('label')
                                if amenity_name:
                                    # Include pricing if available (like StayVista format)
                                    price = amenity.get('price') or amenity.get('rate') or amenity.get('cost')
                                    comment = amenity.get('comment') or amenity.get('note') or amenity.get('description')
                                    
                                    if price or comment:
                                        amenity_str = amenity_name
                                        if price:
                                            try:
                                                price_val = float(price)
                                                if price_val > 0:
                                                    amenity_str += f" (₹{price_val:.2f}"
                                                    if comment:
                                                        amenity_str += f" {comment}"
                                                    amenity_str += ")"
                                                else:
                                                    amenity_str += " (₹0.00)"
                                            except:
                                                if comment:
                                                    amenity_str += f" ({comment})"
                                        elif comment:
                                            amenity_str += f" ({comment})"
                                        data['amenities'].append(amenity_str)
                                    else:
                                        data['amenities'].append(amenity_name)
                            elif isinstance(amenity, str):
                                data['amenities'].append(amenity)
                    
                    # Images
                    images_list = property_data.get('images', []) or property_data.get('photos', [])
                    if isinstance(images_list, list):
                        for img in images_list:
                            if isinstance(img, dict):
                                img_url = img.get('url') or img.get('src') or img.get('image')
                            elif isinstance(img, str):
                                img_url = img
                            else:
                                continue
                            
                            if img_url:
                                full_url = self.scraper.normalize_url(img_url, listing_url)
                                if full_url not in data['image_gallery_urls']:
                                    data['image_gallery_urls'].append(full_url)
                    
                    # Pool check
                    if data.get('amenities'):
                        pool_keywords = ['pool', 'swimming']
                        if any(keyword in ' '.join(data['amenities']).lower() for keyword in pool_keywords):
                            data['pool'] = True
                    
                    # Tags/Badges
                    tags_list = property_data.get('tags', []) or property_data.get('badges', [])
                    if isinstance(tags_list, list):
                        data['tags'] = []
                        for tag in tags_list:
                            if isinstance(tag, dict):
                                tag_name = tag.get('name') or tag.get('label')
                                if tag_name:
                                    data['tags'].append(tag_name)
                            elif isinstance(tag, str):
                                data['tags'].append(tag)
                    
                    # Rating
                    if property_data.get('rating'):
                        try:
                            rating = float(property_data['rating'])
                            if not isinstance(data.get('tags'), list):
                                data['tags'] = []
                            data['tags'].append(f'rating-{rating}')
                        except:
                            pass
                    
                    # Reviews count
                    if property_data.get('reviews_count') or property_data.get('review_count'):
                        reviews_count = property_data.get('reviews_count') or property_data.get('review_count')
                        if not isinstance(data.get('tags'), list):
                            data['tags'] = []
                        data['tags'].append(f'{reviews_count}-reviews')
                    
            except Exception as e:
                logger = logging.getLogger(__name__)
                logger.debug(f"Could not parse __NEXT_DATA__: {e}")
        
        # Extract JSON-LD structured data
        json_ld = self.scraper.extract_json_ld(soup)
        for item in json_ld:
            if isinstance(item, dict):
                # Look for Hotel, VacationRental, or Product types
                if item.get('@type') in ['Hotel', 'VacationRental', 'Product', 'LodgingBusiness']:
                    # Extract title
                    if 'name' in item and not data['title']:
                        data['title'] = item['name']
                    
                    # Extract description
                    if 'description' in item and not data['short_description']:
                        desc = item['description']
                        if isinstance(desc, str):
                            data['short_description'] = desc[:500]
                    
                    # Extract address/location
                    if 'address' in item:
                        addr = item['address']
                        if isinstance(addr, dict):
                            if 'addressLocality' in addr and not data['city_or_area']:
                                data['city_or_area'] = addr['addressLocality']
                            if 'addressRegion' in addr and not data['region']:
                                data['region'] = addr['addressRegion']
                            if 'addressCountry' in addr and not data['country']:
                                country = addr['addressCountry']
                                if isinstance(country, dict):
                                    country = country.get('name', country)
                                # Normalize country code to full name
                                if country in ['IN', 'IND']:
                                    country = 'India'
                                data['country'] = country
                            if 'streetAddress' in addr and not data['exact_address']:
                                data['exact_address'] = addr['streetAddress']
                    
                    # Extract geo coordinates
                    if 'geo' in item:
                        geo = item['geo']
                        if isinstance(geo, dict):
                            if 'latitude' in geo and not data['latitude']:
                                try:
                                    data['latitude'] = float(geo['latitude'])
                                except:
                                    pass
                            if 'longitude' in geo and not data['longitude']:
                                try:
                                    data['longitude'] = float(geo['longitude'])
                                except:
                                    pass
                    
                    # Extract number of rooms/bedrooms
                    if 'numberOfRooms' in item and not data['bedrooms']:
                        try:
                            data['bedrooms'] = int(item['numberOfRooms'])
                        except:
                            pass
                    
                    # Extract images from JSON-LD
                    for img_field in ['image', 'photo']:
                        if img_field in item:
                            img_value = item[img_field]
                            if isinstance(img_value, str):
                                full_url = self.scraper.normalize_url(img_value, listing_url)
                                if full_url not in data['image_gallery_urls']:
                                    data['image_gallery_urls'].append(full_url)
                            elif isinstance(img_value, list):
                                for img in img_value:
                                    if isinstance(img, str):
                                        full_url = self.scraper.normalize_url(img, listing_url)
                                        if full_url not in data['image_gallery_urls']:
                                            data['image_gallery_urls'].append(full_url)
        
        # Fallback: Extract from HTML if not found in JSON
        # Title
        if not data['title']:
            title = self.extract_text(soup, [
                'h1', '.villa-title', '.property-title',
                '.villa-name', '.property-name', '[class*="title"]'
            ])
            if title:
                data['title'] = title
        
        # Description
        if not data['short_description']:
            desc = self.extract_text(soup, [
                '.villa-description', '.property-description',
                '.description', '[class*="description"]',
                'meta[property="og:description"]'
            ])
            if desc:
                data['short_description'] = desc[:500]
        
        # Extract full description HTML
        desc_elem = soup.select_one('.villa-description, .property-description, .description, [class*="description"]')
        if desc_elem and not data.get('full_description_html'):
            data['full_description_html'] = str(desc_elem)
        
        # Location (if not from JSON)
        if not data['country']:
            location = self.extract_location(soup)
            data.update(location)
            if not data['country']:
                data['country'] = 'India'
        
        # Normalize country code to full name
        if data.get('country') in ['IN', 'IND']:
            data['country'] = 'India'
        
        # Extract property specs from HTML text
        text_content = soup.get_text()
        
        # Extract max guests - Lohono uses "Upto X Guests" or "Up to X Guests"
        if not data['max_guests']:
            guests_patterns = [
                r'(?:upto|up\s+to|max|maximum)\s*(\d+)\s*(?:guest|guests?)',
                r'(\d+)\s*(?:guest|guests?|people|persons?)\s*(?:capacity|accommodates?)',
                r'accommodates?\s*(?:up\s+to\s+)?(\d+)',
                r'sleeps?\s*(?:up\s+to\s+)?(\d+)'
            ]
            for pattern in guests_patterns:
                match = re.search(pattern, text_content, re.IGNORECASE)
                if match:
                    try:
                        data['max_guests'] = int(match.group(1))
                        break
                    except:
                        pass
        
        # Extract bedrooms
        if not data['bedrooms']:
            bedroom_patterns = [
                r'(\d+)\s*(?:bedroom|bedrooms?|beds?)\s*(?:dot|•)',
                r'(\d+)\s*(?:bedroom|bedrooms?|beds?)',
                r'(?:bedroom|bedrooms?|bed)s?\s*(?::|\-)?\s*(\d+)'
            ]
            for pattern in bedroom_patterns:
                match = re.search(pattern, text_content, re.IGNORECASE)
                if match:
                    try:
                        data['bedrooms'] = int(match.group(1))
                        break
                    except:
                        pass
        
        # Extract bathrooms
        if not data['bathrooms']:
            bathroom_patterns = [
                r'(\d+)\s*(?:bath|baths?)\s*(?:dot|•)',
                r'(\d+)\s*(?:bathroom|bathrooms?)',
                r'(?:bathroom|bath)s?\s*(?::|\-)?\s*(\d+)'
            ]
            for pattern in bathroom_patterns:
                match = re.search(pattern, text_content, re.IGNORECASE)
                if match:
                    try:
                        data['bathrooms'] = int(match.group(1))
                        break
                    except:
                        pass
        
        # Fallback to general property specs extraction
        specs = self.extract_property_specs(soup)
        if not data['bedrooms']:
            data['bedrooms'] = specs.get('bedrooms')
        if not data['bathrooms']:
            data['bathrooms'] = specs.get('bathrooms')
        if not data['max_guests']:
            data['max_guests'] = specs.get('max_guests')
        if specs.get('property_type'):
            data['property_type'] = specs['property_type']
        
        # Extract price - Lohono shows "₹ X,XXX / night excluding taxes"
        # Try multiple methods to extract price from individual page
        if not data.get('price_from_per_night'):
            # Method 1: Look for price patterns in text
            price_patterns = [
                r'₹\s*([\d,]+)\s*(?:per\s+night|/night|pn)\s*(?:excluding|excl\.?)?\s*(?:taxes|tax)?',
                r'(?:for\s+\d+\s+rooms?\s+)?₹\s*([\d,]+)\s*(?:per\s+night|/night)',
                r'₹\s*([\d,]+)\s*(?:for\s+\d+\s+rooms?)',
                r'starts\s+from\s*₹\s*([\d,]+)',
                r'₹\s*([\d,]+)\s*/?\s*night',
            ]
            
            for pattern in price_patterns:
                match = re.search(pattern, text_content, re.IGNORECASE)
                if match:
                    try:
                        price_str = match.group(1).replace(',', '')
                        price_val = float(price_str)
                        if 5000 <= price_val <= 500000:  # Reasonable range
                            data['price_from_per_night'] = price_val
                            if not data['currency']:
                                data['currency'] = 'INR'
                            break
                    except:
                        pass
            
            # Method 2: Find all prices and use the most common reasonable one
            if not data.get('price_from_per_night'):
                all_prices = re.findall(r'₹\s*([\d,]+)', text_content)
                if all_prices:
                    # Filter out very small prices and very large ones
                    valid_prices = []
                    for price_str in all_prices:
                        try:
                            price_val = float(price_str.replace(',', ''))
                            # Base prices are usually between 5,000 and 500,000 INR
                            if 5000 <= price_val <= 500000:
                                valid_prices.append(price_val)
                        except:
                            pass
                    if valid_prices:
                        # Use the most common price (or smallest if all different)
                        price_counts = Counter(valid_prices)
                        if price_counts:
                            # Use the most common price
                            most_common_price = price_counts.most_common(1)[0][0]
                            data['price_from_per_night'] = most_common_price
                            data['currency'] = 'INR'
            
            # Method 3: Look in specific price elements
            if not data.get('price_from_per_night'):
                price_elements = soup.find_all(string=re.compile(r'₹\s*[\d,]+', re.I))
                for elem in price_elements:
                    if isinstance(elem, str):
                        text = elem
                    else:
                        text = elem.get_text()
                    
                    for pattern in price_patterns:
                        match = re.search(pattern, text, re.IGNORECASE)
                        if match:
                            try:
                                price_str = match.group(1).replace(',', '')
                                price_val = float(price_str)
                                if 5000 <= price_val <= 500000:
                                    data['price_from_per_night'] = price_val
                                    data['currency'] = 'INR'
                                    break
                            except:
                                continue
                    if data.get('price_from_per_night'):
                        break
        
        # Extract amenities - Lohono has a specific "Amenities" section
        if not data.get('amenities') or len(data.get('amenities', [])) == 0:
            # Common Lohono amenities to look for
            common_amenities = [
                'Gas Hob', 'Coffee Machine', 'Washing Machine', 'Housekeeping', 'Security',
                'Complimentary Breakfast', 'Toiletries', 'Welcome', 'Sheets & Towels',
                'Music Player', 'Caretaker', 'Oven', 'Unlimited WiFi', 'Private Pool',
                'WiFi', 'Pool', 'Breakfast', 'Air Conditioning', 'TV', 'Kitchen'
            ]
            
            # First, try to find amenities in __NEXT_DATA__
            if next_data_script:
                try:
                    next_data = json.loads(next_data_script.string)
                    def find_amenities_in_dict(d):
                        """Recursively search for amenities in nested dict"""
                        amenities_found = []
                        if isinstance(d, dict):
                            for key, value in d.items():
                                if 'amenit' in key.lower() and isinstance(value, list):
                                    for item in value:
                                        if isinstance(item, dict):
                                            amenity_name = item.get('name') or item.get('title') or item.get('label')
                                            if amenity_name:
                                                amenities_found.append(amenity_name)
                                        elif isinstance(item, str):
                                            amenities_found.append(item)
                                elif isinstance(value, (dict, list)):
                                    amenities_found.extend(find_amenities_in_dict(value))
                        elif isinstance(d, list):
                            for item in d:
                                amenities_found.extend(find_amenities_in_dict(item))
                        return amenities_found
                    
                    amenities_from_json = find_amenities_in_dict(next_data)
                    if amenities_from_json:
                        data['amenities'] = list(set(amenities_from_json))
                except:
                    pass
            
            # If not found in JSON, try HTML extraction
            if not data.get('amenities') or len(data.get('amenities', [])) == 0:
                # Look for text containing amenity names
                text_content_lower = text_content.lower()
                found_amenities = []
                for amenity in common_amenities:
                    # Check if amenity appears in the text (case insensitive)
                    if amenity.lower() in text_content_lower:
                        found_amenities.append(amenity)
                
                if found_amenities:
                    data['amenities'] = found_amenities
                else:
                    # Try to find amenities section in HTML
                    amenities_section = None
                    # Look for section or div containing "Amenities"
                    for elem in soup.find_all(['section', 'div', 'article']):
                        text = elem.get_text()
                        if 'amenities' in text.lower() and 'gas hob' in text.lower():
                            amenities_section = elem
                            break
                    
                    if amenities_section:
                        # Extract amenity names from the section
                        amenity_text = amenities_section.get_text()
                        for amenity in common_amenities:
                            if amenity.lower() in amenity_text.lower():
                                if amenity not in data.get('amenities', []):
                                    if not data.get('amenities'):
                                        data['amenities'] = []
                                    data['amenities'].append(amenity)
            
            # If still no amenities, try the base extractor method
            if not data.get('amenities') or len(data.get('amenities', [])) == 0:
                amenities = self.extract_amenities(soup)
                if amenities:
                    data['amenities'] = amenities
        
        # Infer boolean fields (only if not already set)
        if data.get('pool') is None:
            data['pool'] = self.infer_pool(soup, data.get('amenities', []))
        if data.get('beachfront') is None:
            data['beachfront'] = self.infer_beachfront(soup)
        if data.get('staff_included') is None:
            data['staff_included'] = self.infer_staff_included(soup)
        if not data.get('meals_included'):
            data['meals_included'] = self.extract_meals_info(soup)
        
        # Extract pricing (only if not already extracted)
        if not data.get('price_from_per_night'):
            pricing = self.extract_pricing(soup)
            if pricing.get('price_from_per_night'):
                data.update(pricing)
        if not data.get('currency'):
            data['currency'] = 'INR'
        
        # Extract images (add to existing from JSON-LD)
        images = self.scraper.extract_images(soup, listing_url)
        for img in images:
            if img not in data['image_gallery_urls']:
                data['image_gallery_urls'].append(img)
        
        # Set cover image
        if data['image_gallery_urls']:
            data['cover_image_url'] = data['image_gallery_urls'][0]
            # Limit to 20 images
            data['image_gallery_urls'] = data['image_gallery_urls'][:20]
        
        # Extract check-in/check-out times - Lohono format: "Check In - 2 PM | Check Out - 11 AM"
        if not data.get('check_in_time') or not data.get('check_out_time'):
            check_in_out_match = re.search(r'check\s+in\s*[-–]\s*(\d{1,2})\s*(am|pm|AM|PM).*?check\s+out\s*[-–]\s*(\d{1,2})\s*(am|pm|AM|PM)', text_content, re.IGNORECASE)
            if check_in_out_match:
                check_in_hour = int(check_in_out_match.group(1))
                check_in_period = check_in_out_match.group(2).upper()
                check_out_hour = int(check_in_out_match.group(3))
                check_out_period = check_in_out_match.group(4).upper()
                
                # Convert to 24-hour format
                if check_in_period == 'PM' and check_in_hour != 12:
                    check_in_hour += 12
                elif check_in_period == 'AM' and check_in_hour == 12:
                    check_in_hour = 0
                data['check_in_time'] = f"{check_in_hour}:00"
                
                if check_out_period == 'PM' and check_out_hour != 12:
                    check_out_hour += 12
                elif check_out_period == 'AM' and check_out_hour == 12:
                    check_out_hour = 0
                data['check_out_time'] = f"{check_out_hour}:00"
            else:
                # Fallback to simpler patterns
                if not data.get('check_in_time'):
                    check_in_match = re.search(r'check[-\s]?in[:\s-]+(\d{1,2})\s*(am|pm|AM|PM)', text_content, re.IGNORECASE)
                    if check_in_match:
                        hour = int(check_in_match.group(1))
                        period = check_in_match.group(2).upper()
                        if period == 'PM' and hour != 12:
                            hour += 12
                        elif period == 'AM' and hour == 12:
                            hour = 0
                        data['check_in_time'] = f"{hour}:00"
                if not data.get('check_out_time'):
                    check_out_match = re.search(r'check[-\s]?out[:\s-]+(\d{1,2})\s*(am|pm|AM|PM)', text_content, re.IGNORECASE)
                    if check_out_match:
                        hour = int(check_out_match.group(1))
                        period = check_out_match.group(2).upper()
                        if period == 'PM' and hour != 12:
                            hour += 12
                        elif period == 'AM' and hour == 12:
                            hour = 0
                        data['check_out_time'] = f"{hour}:00"
        
        # Extract rating and reviews - format: "4.9" with "21 Reviews"
        rating_match = re.search(r'(\d+\.?\d*)\s*(?:icon|star|rating)', text_content, re.IGNORECASE)
        if rating_match:
            try:
                rating = float(rating_match.group(1))
                if not isinstance(data.get('tags'), list):
                    data['tags'] = []
                data['tags'].append(f'rating-{rating}')
            except:
                pass
        
        reviews_match = re.search(r'(\d+)\s*(?:reviews?|ratings?)', text_content, re.IGNORECASE)
        if reviews_match:
            reviews_count = reviews_match.group(1)
            if not isinstance(data.get('tags'), list):
                data['tags'] = []
            data['tags'].append(f'{reviews_count}-reviews')
        
        # Extract house rules
        house_rules_section = soup.find(string=re.compile('House rules', re.I))
        if house_rules_section:
            rules_parent = house_rules_section.find_parent(['section', 'div', 'article'])
            if rules_parent:
                rules_text = rules_parent.get_text()
                # Clean up the text
                rules_text = re.sub(r'\s+', ' ', rules_text).strip()
                if rules_text and len(rules_text) > 50:  # Make sure it's substantial
                    if data.get('full_description_html'):
                        data['full_description_html'] += f'<div class="house-rules"><h3>House Rules</h3><p>{rules_text}</p></div>'
                    else:
                        data['full_description_html'] = f'<div class="house-rules"><h3>House Rules</h3><p>{rules_text}</p></div>'
        
        # Extract cancellation policy
        cancellation_section = soup.find(string=re.compile('Cancellation policy', re.I))
        if cancellation_section:
            cancel_parent = cancellation_section.find_parent(['section', 'div', 'article'])
            if cancel_parent:
                cancel_text = cancel_parent.get_text()
                # Clean up the text
                cancel_text = re.sub(r'\s+', ' ', cancel_text).strip()
                if cancel_text and len(cancel_text) > 50:
                    data['cancellation_policy_summary'] = cancel_text[:500]
                    if data.get('full_description_html'):
                        data['full_description_html'] += f'<div class="cancellation-policy"><h3>Cancellation Policy</h3><p>{cancel_text}</p></div>'
        
        # First, check if we have price from collection page
        clean_listing_url = listing_url.split('?')[0].rstrip('/')  # Remove query params and trailing slash
        
        # Try exact match first
        if not data.get('price_from_per_night') and clean_listing_url in self.collection_page_prices:
            data['price_from_per_night'] = self.collection_page_prices[clean_listing_url]
            data['currency'] = 'INR'
            logger = logging.getLogger(__name__)
            logger.debug(f"Found price {data['price_from_per_night']} for {clean_listing_url}")
        else:
            # Try to find price with different URL formats
            # Sometimes URLs might have trailing slashes or different formats
            price_found = False
            for stored_url, price in self.collection_page_prices.items():
                stored_clean = stored_url.split('?')[0].rstrip('/')
                
                # Normalize both URLs for comparison
                stored_normalized = stored_clean.lower()
                listing_normalized = clean_listing_url.lower()
                
                # Check if they match (accounting for trailing slashes, etc.)
                if stored_normalized == listing_normalized:
                    if not data.get('price_from_per_night'):
                        data['price_from_per_night'] = price
                        data['currency'] = 'INR'
                        price_found = True
                        logger = logging.getLogger(__name__)
                        logger.debug(f"Matched price {price} by normalized URL")
                    break
                
                # Also try matching by villa slug (most reliable)
                stored_slug = stored_clean.split('/')[-1].lower()
                listing_slug = clean_listing_url.split('/')[-1].lower()
                if stored_slug == listing_slug and stored_slug and len(stored_slug) > 3:
                    if not data.get('price_from_per_night'):
                        data['price_from_per_night'] = price
                        data['currency'] = 'INR'
                        price_found = True
                        logger = logging.getLogger(__name__)
                        logger.debug(f"Matched price {price} by slug: {listing_slug}")
                    break
            
            if not price_found and self.collection_page_prices:
                logger = logging.getLogger(__name__)
                logger.debug(f"Could not match price for {clean_listing_url}")
                logger.debug(f"Listing slug: {clean_listing_url.split('/')[-1]}")
                logger.debug(f"Available prices for slugs: {[url.split('/')[-1] for url in list(self.collection_page_prices.keys())[:5]]}")
                
                # Last resort: try partial URL matching
                listing_slug = clean_listing_url.split('/')[-1]
                for stored_url, price in self.collection_page_prices.items():
                    stored_slug = stored_url.split('/')[-1]
                    # Try fuzzy matching (slug contains listing slug or vice versa)
                    if listing_slug in stored_slug or stored_slug in listing_slug:
                        if len(listing_slug) > 5 and len(stored_slug) > 5:  # Make sure slugs are substantial
                            data['price_from_per_night'] = price
                            data['currency'] = 'INR'
                            logger.debug(f"Matched price {price} by fuzzy slug match: {listing_slug} <-> {stored_slug}")
                            break
        
        # Improve price extraction - look in __NEXT_DATA__ more carefully
        if not data.get('price_from_per_night') and next_data_script:
            try:
                next_data = json.loads(next_data_script.string)
                # Deep search for price in the JSON structure
                def find_price_in_dict(d, path=""):
                    """Recursively search for price in nested dict"""
                    if isinstance(d, dict):
                        for key, value in d.items():
                            if 'price' in key.lower() and isinstance(value, (int, float)):
                                return value
                            if isinstance(value, (dict, list)):
                                result = find_price_in_dict(value, f"{path}.{key}")
                                if result:
                                    return result
                    elif isinstance(d, list):
                        for item in d:
                            result = find_price_in_dict(item, path)
                            if result:
                                return result
                    return None
                
                price = find_price_in_dict(next_data)
                if price and 5000 <= price <= 500000:  # Reasonable range
                    data['price_from_per_night'] = float(price)
                    data['currency'] = 'INR'
            except:
                pass
        
        # Improve description extraction - get the full description text
        if not data.get('full_description_html') or len(data.get('full_description_html', '')) < 100:
            # Look for description paragraphs
            desc_selectors = [
                'p:contains("Nestled")',
                'p:contains("Immerse")',
                '[class*="description"] p',
                '[class*="overview"] p',
                'section:has-text("Nestled") p',
                'div:has-text("Nestled") p'
            ]
            desc_paragraphs = []
            for selector in desc_selectors:
                try:
                    paras = soup.select(selector)
                    for para in paras:
                        text = para.get_text(strip=True)
                        if text and len(text) > 50:
                            # Check if it's a meaningful description (not just "Stay charges")
                            if 'Nestled' in text or 'Immerse' in text or ('villa' in text.lower() and len(text) > 100):
                                desc_paragraphs.append(f'<p>{text}</p>')
                except:
                    continue
            
            if desc_paragraphs:
                data['full_description_html'] = ''.join(desc_paragraphs)
                data['short_description'] = ' '.join([p.replace('<p>', '').replace('</p>', '') for p in desc_paragraphs])[:500]
        
        # Extract Spaces/Room details (similar to StayVista)
        spaces_html = ''
        # Look for bedroom details section
        bedroom_section = soup.find(string=re.compile('Bedroom Details', re.I))
        if bedroom_section:
            bedroom_parent = bedroom_section.find_parent(['section', 'div', 'article'])
            if bedroom_parent:
                spaces_html += '<div class="spaces"><h3>Bedroom Details</h3>'
                # Find all bedroom items
                bedroom_items = bedroom_parent.find_all(['div', 'li', 'article'], class_=re.compile(r'bedroom|room', re.I))
                for item in bedroom_items[:10]:  # Limit to 10 bedrooms
                    text = item.get_text(strip=True)
                    if text and len(text) > 20 and ('bed' in text.lower() or 'floor' in text.lower()):
                        spaces_html += f'<div class="space"><p>{text}</p></div>'
                spaces_html += '</div>'
        
        # Extract FAQ section
        faq_html = ''
        faq_section = soup.find(string=re.compile('FAQ|Frequently Asked', re.I))
        if not faq_section:
            # Also check for common FAQ patterns
            for elem in soup.find_all(['section', 'div']):
                text = elem.get_text()
                if 'frequently asked' in text.lower() or ('question' in text.lower() and 'answer' in text.lower()):
                    faq_section = elem
                    break
        
        if faq_section:
            if isinstance(faq_section, str):
                faq_parent = faq_section.find_parent(['section', 'div', 'article'])
            else:
                faq_parent = faq_section
            
            if faq_parent:
                faq_html = '<div class="faq"><h3>FAQ</h3>'
                # Find question-answer pairs
                qa_items = faq_parent.find_all(['div', 'li', 'article'], class_=re.compile(r'faq|question|answer', re.I))
                for item in qa_items[:10]:  # Limit to 10 FAQs
                    text = item.get_text(strip=True)
                    if text and len(text) > 30:
                        # Try to split into question and answer
                        if '?' in text:
                            parts = text.split('?', 1)
                            if len(parts) == 2:
                                faq_html += f'<div class="faq-item"><h4>{parts[0]}?</h4><p>{parts[1]}</p></div>'
                            else:
                                faq_html += f'<div class="faq-item"><p>{text}</p></div>'
                faq_html += '</div>'
        
        # Add spaces and FAQ to full description
        if spaces_html or faq_html:
            if data.get('full_description_html'):
                data['full_description_html'] += spaces_html + faq_html
            else:
                data['full_description_html'] = spaces_html + faq_html
        
        return data


class SaffronStaysExtractor(BaseExtractor):
    """Extractor for Saffron Stays (saffronstays.com)"""
    
    def __init__(self, scraper):
        super().__init__(scraper)
        self.supplier_name = "Saffron Stays"
        self.supplier_website = "saffronstays.com"
        self.base_url = "https://www.saffronstays.com"
    
    def extract_listing_urls(self, collection_url: str) -> List[str]:
        urls = []
        soup = self.scraper.fetch_page(collection_url)
        if not soup:
            return urls
        
        for link in soup.find_all('a', href=True):
            href = link['href']
            if '/home/' in href or '/property/' in href or '/villa/' in href:
                full_url = self.scraper.normalize_url(href, self.base_url)
                if full_url not in urls:
                    urls.append(full_url)
        
        return list(set(urls))
    
    def extract_property_data(self, listing_url: str) -> Optional[Dict]:
        extractor = StayVistaExtractor(self.scraper)
        data = extractor.extract_property_data(listing_url)
        if data:
            data['supplier_name'] = self.supplier_name
            data['supplier_website'] = self.supplier_website
        return data


class StayElivaasExtractor(BaseExtractor):
    """Extractor for Stay Elivaas (elivaas.com)"""
    
    def __init__(self, scraper):
        super().__init__(scraper)
        self.supplier_name = "Stay Elivaas"
        self.supplier_website = "elivaas.com"
        self.base_url = "https://www.elivaas.com"
    
    def extract_listing_urls(self, collection_url: str) -> List[str]:
        urls = []
        soup = self.scraper.fetch_page(collection_url)
        if not soup:
            return urls
        
        for link in soup.find_all('a', href=True):
            href = link['href']
            if '/property/' in href or '/villa/' in href:
                full_url = self.scraper.normalize_url(href, self.base_url)
                if full_url not in urls:
                    urls.append(full_url)
        
        return list(set(urls))
    
    def extract_property_data(self, listing_url: str) -> Optional[Dict]:
        extractor = StayVistaExtractor(self.scraper)
        data = extractor.extract_property_data(listing_url)
        if data:
            data['supplier_name'] = self.supplier_name
            data['supplier_website'] = self.supplier_website
        return data


class LuxurySignatureExtractor(BaseExtractor):
    """Extractor for The Luxury Signature (theluxurysignature.com)"""
    
    def __init__(self, scraper):
        super().__init__(scraper)
        self.supplier_name = "The Luxury Signature"
        self.supplier_website = "theluxurysignature.com"
        self.base_url = "https://www.theluxurysignature.com"
    
    def extract_listing_urls(self, collection_url: str) -> List[str]:
        urls = []
        soup = self.scraper.fetch_page(collection_url)
        if not soup:
            return urls
        
        for link in soup.find_all('a', href=True):
            href = link['href']
            if '/villa/' in href or '/property/' in href or '/listing/' in href:
                full_url = self.scraper.normalize_url(href, self.base_url)
                if full_url not in urls:
                    urls.append(full_url)
        
        return list(set(urls))
    
    def extract_property_data(self, listing_url: str) -> Optional[Dict]:
        extractor = StayVistaExtractor(self.scraper)
        data = extractor.extract_property_data(listing_url)
        if data:
            data['supplier_name'] = self.supplier_name
            data['supplier_website'] = self.supplier_website
            # Force correct country for Bali
            data['country'] = 'Indonesia'
            if not data['region']:
                data['region'] = 'Bali'
        return data


class LuxeNomadExtractor(BaseExtractor):
    """Extractor for The Luxe Nomad (theluxenomad.com)"""
    
    def __init__(self, scraper):
        super().__init__(scraper)
        self.supplier_name = "The Luxe Nomad"
        self.supplier_website = "theluxenomad.com"
        self.base_url = "https://theluxenomad.com"
    
    def extract_listing_urls(self, collection_url: str) -> List[str]:
        urls = []
        soup = self.scraper.fetch_page(collection_url)
        if not soup:
            return urls
        
        for link in soup.find_all('a', href=True):
            href = link['href']
            if '/villa/' in href or '/property/' in href or '/listing/' in href:
                full_url = self.scraper.normalize_url(href, self.base_url)
                if full_url not in urls:
                    urls.append(full_url)
        
        return list(set(urls))
    
    def extract_property_data(self, listing_url: str) -> Optional[Dict]:
        extractor = StayVistaExtractor(self.scraper)
        data = extractor.extract_property_data(listing_url)
        if data:
            data['supplier_name'] = self.supplier_name
            data['supplier_website'] = self.supplier_website
            # Force correct country for Bali
            data['country'] = 'Indonesia'
            if not data['region']:
                data['region'] = 'Bali'
        return data


class BaliSuperhostExtractor(BaseExtractor):
    """Extractor for Bali Superhost (balisuperhost.com)"""
    
    def __init__(self, scraper):
        super().__init__(scraper)
        self.supplier_name = "Bali Superhost"
        self.supplier_website = "balisuperhost.com"
        self.base_url = "https://balisuperhost.com"
    
    def extract_listing_urls(self, collection_url: str) -> List[str]:
        urls = []
        soup = self.scraper.fetch_page(collection_url)
        if not soup:
            return urls
        
        for link in soup.find_all('a', href=True):
            href = link['href']
            if '/project/' in href or '/villa/' in href or '/property/' in href:
                full_url = self.scraper.normalize_url(href, self.base_url)
                if full_url not in urls:
                    urls.append(full_url)
        
        return list(set(urls))
    
    def extract_property_data(self, listing_url: str) -> Optional[Dict]:
        extractor = StayVistaExtractor(self.scraper)
        data = extractor.extract_property_data(listing_url)
        if data:
            data['supplier_name'] = self.supplier_name
            data['supplier_website'] = self.supplier_website
            if not data['country']:
                data['country'] = 'Indonesia'
            if not data['region']:
                data['region'] = 'Bali'
        return data


class VillaBaliManagementExtractor(BaseExtractor):
    """Extractor for Villa Bali Management (villabalimanagement.com)"""
    
    def __init__(self, scraper):
        super().__init__(scraper)
        self.supplier_name = "Villa Bali Management"
        self.supplier_website = "villabalimanagement.com"
        self.base_url = "https://www.villabalimanagement.com"
    
    def extract_listing_urls(self, collection_url: str) -> List[str]:
        urls = []
        soup = self.scraper.fetch_page(collection_url)
        if not soup:
            return urls
        
        for link in soup.find_all('a', href=True):
            href = link['href']
            if '/properties/' in href or '/villa/' in href or '/property/' in href:
                full_url = self.scraper.normalize_url(href, self.base_url)
                if full_url not in urls:
                    urls.append(full_url)
        
        return list(set(urls))
    
    def extract_property_data(self, listing_url: str) -> Optional[Dict]:
        extractor = StayVistaExtractor(self.scraper)
        data = extractor.extract_property_data(listing_url)
        if data:
            data['supplier_name'] = self.supplier_name
            data['supplier_website'] = self.supplier_website
            # Force correct country and region for Bali
            data['country'] = 'Indonesia'
            if not data['region']:
                data['region'] = 'Bali'
        return data


class AirbnbExtractor(BaseExtractor):
    """Extractor for Airbnb host profile"""
    
    def __init__(self, scraper):
        super().__init__(scraper)
        self.supplier_name = "Airbnb – specific host profile"
        self.supplier_website = "airbnb.co.in"
        self.base_url = "https://www.airbnb.co.in"
    
    def extract_listing_urls(self, profile_url: str) -> List[str]:
        """Extract listing URLs from Airbnb host profile"""
        urls = []
        soup = self.scraper.fetch_page(profile_url)
        if not soup:
            return urls
        
        # Airbnb listings are typically in specific containers
        # Note: Airbnb may have dynamic content, so this may need adjustment
        for link in soup.find_all('a', href=True):
            href = link['href']
            if '/rooms/' in href:
                full_url = self.scraper.normalize_url(href, self.base_url)
                if full_url not in urls:
                    urls.append(full_url)
        
        return list(set(urls))
    
    def extract_property_data(self, listing_url: str) -> Optional[Dict]:
        """Extract property data from Airbnb listing"""
        soup = self.scraper.fetch_page(listing_url)
        if not soup:
            return None
        
        data = self.create_base_property(listing_url)
        
        # Extract title
        title = self.extract_text(soup, [
            'h1', '[data-testid="listing-title"]', '.listing-title'
        ])
        if title:
            data['title'] = title
        
        # Extract description
        desc = self.extract_text(soup, [
            '[data-testid="listing-description"]', '.listing-description'
        ])
        if desc:
            data['short_description'] = desc[:500]
        
        # Extract location (Airbnb typically shows city/region)
        location = self.extract_location(soup)
        data.update(location)
        
        # Extract property specs
        specs = self.extract_property_specs(soup)
        data.update(specs)
        
        # Extract amenities
        amenities = self.extract_amenities(soup)
        data['amenities'] = amenities
        
        # Infer boolean fields
        data['pool'] = self.infer_pool(soup, amenities)
        data['beachfront'] = self.infer_beachfront(soup)
        data['staff_included'] = self.infer_staff_included(soup)
        
        # Extract pricing
        pricing = self.extract_pricing(soup)
        data.update(pricing)
        if not data['currency']:
            data['currency'] = 'USD'
        
        # Extract images
        images = self.scraper.extract_images(soup, listing_url)
        if images:
            data['cover_image_url'] = images[0]
            data['image_gallery_urls'] = images
        
        return data

