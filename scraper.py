#!/usr/bin/env python3
"""
Villa Database Scraper
Extracts structured villa data from multiple suppliers while respecting robots.txt
"""

import json
import re
import time
import hashlib
import logging
from typing import Dict, List, Optional, Set
from urllib.parse import urljoin, urlparse, parse_qs
from urllib.robotparser import RobotFileParser
from urllib.request import urlopen

import requests
from bs4 import BeautifulSoup

# Import extractors from separate module
from extractors import (
    StayVistaExtractor, LohonoStaysExtractor, SaffronStaysExtractor,
    StayElivaasExtractor, LuxurySignatureExtractor, LuxeNomadExtractor,
    BaliSuperhostExtractor, VillaBaliManagementExtractor, AirbnbExtractor
)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('scraper.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


class RobotsChecker:
    """Check robots.txt compliance before scraping"""
    
    def __init__(self):
        self.parsers: Dict[str, RobotFileParser] = {}
        self.user_agent = "VillaScraper/1.0"
    
    def can_fetch(self, url: str) -> bool:
        """Check if URL can be fetched according to robots.txt"""
        parsed = urlparse(url)
        base_url = f"{parsed.scheme}://{parsed.netloc}"
        
        if base_url not in self.parsers:
            rp = RobotFileParser()
            robots_url = urljoin(base_url, '/robots.txt')
            try:
                rp.set_url(robots_url)
                rp.read()
                self.parsers[base_url] = rp
                logger.info(f"Loaded robots.txt from {robots_url}")
            except Exception as e:
                logger.warning(f"Could not load robots.txt from {robots_url}: {e}")
                # If we can't load robots.txt, assume it's allowed (permissive)
                return True
        
        return self.parsers[base_url].can_fetch(self.user_agent, url)


class WebScraper:
    """Base web scraper with robots.txt checking"""
    
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        })
        self.robots_checker = RobotsChecker()
        self.visited_urls: Set[str] = set()
        self.delay = 1.0  # Delay between requests in seconds
    
    def fetch_page(self, url: str) -> Optional[BeautifulSoup]:
        """Fetch and parse a web page, respecting robots.txt"""
        if url in self.visited_urls:
            return None
        
        if not self.robots_checker.can_fetch(url):
            logger.warning(f"robots.txt disallows: {url}")
            return None
        
        try:
            time.sleep(self.delay)  # Be respectful with rate limiting
            response = self.session.get(url, timeout=30)
            response.raise_for_status()
            self.visited_urls.add(url)
            return BeautifulSoup(response.content, 'lxml')
        except Exception as e:
            logger.error(f"Error fetching {url}: {e}")
            return None
    
    def extract_json_ld(self, soup: BeautifulSoup) -> List[Dict]:
        """Extract JSON-LD structured data"""
        json_ld_data = []
        for script in soup.find_all('script', type='application/ld+json'):
            try:
                data = json.loads(script.string)
                if isinstance(data, list):
                    json_ld_data.extend(data)
                else:
                    json_ld_data.append(data)
            except:
                pass
        return json_ld_data
    
    def extract_meta_property(self, soup: BeautifulSoup, prop: str) -> Optional[str]:
        """Extract OpenGraph or other meta property"""
        meta = soup.find('meta', property=prop)
        if meta and meta.get('content'):
            return meta['content'].strip()
        return None
    
    def extract_meta_name(self, soup: BeautifulSoup, name: str) -> Optional[str]:
        """Extract meta tag by name"""
        meta = soup.find('meta', attrs={'name': name})
        if meta and meta.get('content'):
            return meta['content'].strip()
        return None
    
    def clean_text(self, text: str) -> str:
        """Clean and normalize text"""
        if not text:
            return ""
        # Remove extra whitespace
        text = re.sub(r'\s+', ' ', text)
        return text.strip()
    
    def extract_number(self, text: str) -> Optional[int]:
        """Extract first integer from text"""
        if not text:
            return None
        match = re.search(r'\d+', str(text))
        return int(match.group()) if match else None
    
    def normalize_url(self, url: str, base_url: str) -> str:
        """Normalize and resolve relative URLs"""
        if not url:
            return ""
        if url.startswith('//'):
            return f"https:{url}"
        if url.startswith('/'):
            parsed = urlparse(base_url)
            return f"{parsed.scheme}://{parsed.netloc}{url}"
        if not url.startswith('http'):
            return urljoin(base_url, url)
        return url
    
    def extract_images(self, soup: BeautifulSoup, base_url: str, max_images: int = 20) -> List[str]:
        """Extract property image URLs"""
        images = []
        seen = set()
        
        # First, try to find image galleries with common selectors
        gallery_selectors = [
            '.gallery img', '.image-gallery img', '.photo-gallery img',
            '.property-images img', '.villa-images img', '.listing-images img',
            '.carousel img', '.slider img', '.swiper img',
            '[class*="gallery"] img', '[class*="image"] img', '[class*="photo"] img',
            '[id*="gallery"] img', '[id*="images"] img'
        ]
        
        for selector in gallery_selectors:
            gallery_imgs = soup.select(selector)
            for img in gallery_imgs:
                src = (img.get('src') or img.get('data-src') or img.get('data-lazy-src') or 
                       img.get('data-original') or img.get('data-image') or img.get('data-url'))
                if src:
                    full_url = self.normalize_url(src, base_url)
                    if full_url and full_url not in seen and self._is_valid_image_url(full_url):
                        images.append(full_url)
                        seen.add(full_url)
                        if len(images) >= max_images:
                            return images
        
        # Also check OpenGraph image (usually the cover/hero image)
        og_image = self.extract_meta_property(soup, 'og:image')
        if og_image:
            full_url = self.normalize_url(og_image, base_url)
            if full_url and full_url not in seen and self._is_valid_image_url(full_url):
                images.insert(0, full_url)  # Put cover image first
                seen.add(full_url)
        
        # Extract from all img tags (less restrictive)
        for img in soup.find_all('img'):
            src = (img.get('src') or img.get('data-src') or img.get('data-lazy-src') or 
                   img.get('data-original') or img.get('data-image') or img.get('data-url'))
            if not src:
                continue
            
            full_url = self.normalize_url(src, base_url)
            
            # Skip if already seen or invalid
            if full_url in seen or not self._is_valid_image_url(full_url):
                continue
            
            # Skip small images (likely icons) - check width/height if available
            width = img.get('width') or img.get('data-width')
            height = img.get('height') or img.get('data-height')
            if width and height:
                try:
                    if int(width) < 200 or int(height) < 200:
                        continue
                except:
                    pass
            
            images.append(full_url)
            seen.add(full_url)
            if len(images) >= max_images:
                break
        
        # Check structured data (JSON-LD)
        json_ld = self.extract_json_ld(soup)
        for data in json_ld:
            if isinstance(data, dict):
                # Check for image fields
                for img_field in ['image', 'photo', 'photos', 'images', 'thumbnailUrl', 'contentUrl']:
                    if img_field in data:
                        img_value = data[img_field]
                        if isinstance(img_value, str):
                            full_url = self.normalize_url(img_value, base_url)
                            if full_url and full_url not in seen and self._is_valid_image_url(full_url):
                                images.append(full_url)
                                seen.add(full_url)
                        elif isinstance(img_value, list):
                            for img in img_value:
                                if isinstance(img, str):
                                    full_url = self.normalize_url(img, base_url)
                                    if full_url and full_url not in seen and self._is_valid_image_url(full_url):
                                        images.append(full_url)
                                        seen.add(full_url)
                        elif isinstance(img_value, dict) and 'url' in img_value:
                            full_url = self.normalize_url(img_value['url'], base_url)
                            if full_url and full_url not in seen and self._is_valid_image_url(full_url):
                                images.append(full_url)
                                seen.add(full_url)
        
        return images[:max_images]
    
    def _is_valid_image_url(self, url: str) -> bool:
        """Check if URL is a valid property image"""
        if not url or len(url) < 10:
            return False
        
        url_lower = url.lower()
        
        # Skip obvious non-property images
        skip_patterns = ['logo', 'icon', 'avatar', 'button', 'badge', 'favicon', 
                        'spinner', 'loader', 'placeholder', 'default', 'empty']
        if any(pattern in url_lower for pattern in skip_patterns):
            return False
        
        # Check if it's an image file
        image_extensions = ['.jpg', '.jpeg', '.png', '.webp', '.gif']
        if not any(ext in url_lower for ext in image_extensions):
            # Might be a CDN URL without extension, check if it looks like an image URL
            if 'image' not in url_lower and 'photo' not in url_lower and 'img' not in url_lower:
                # Could still be valid if it's from a known image CDN
                image_cdns = ['cloudinary', 'imgix', 'unsplash', 'pexels', 'images.unsplash']
                if not any(cdn in url_lower for cdn in image_cdns):
                    return False
        
        return True


# SupplierExtractor base class is now in extractors.py


def main():
    """Main orchestration function"""
    scraper = WebScraper()
    
    # Define suppliers and their collection URLs
    suppliers = [
        {
            'name': 'Stay Vista',
            'extractor': StayVistaExtractor(scraper),
            'collection_urls': [
                'https://www.stayvista.com'
            ]
        },
        {
            'name': 'Lohono Stays',
            'extractor': LohonoStaysExtractor(scraper),
            'collection_urls': [
                'https://www.lohono.com/villas',
                'https://www.lohono.com/villas/india/goa',
                'https://www.lohono.com/villas/india/maharashtra',
                'https://www.lohono.com/villas/india/karnataka',
                'https://www.lohono.com/villas/india/kerala',
                'https://www.lohono.com/villas/india/himachal-pradesh',
                'https://www.lohono.com/villas/india/uttarakhand',
                'https://www.lohono.com/villas/india/rajasthan',
                'https://www.lohono.com/villas/india/tamil-nadu'
            ]
        },
        {
            'name': 'Saffron Stays',
            'extractor': SaffronStaysExtractor(scraper),
            'collection_urls': [
                'https://www.saffronstays.com',
                'https://www.saffronstays.com/villas/villas-in-North%20Goa?location=North+goa&checkin=&checkout=&guests=1&rooms=1&lat=&lon=&amenities=&events=&pocket=&same_day=&club=&signature=&breakfast=&radius=2&more=&classification=&top_rated=&distance=&page=1&adults=0&children=0&infants=0&pets=0',
                'https://www.saffronstays.com/our-homes',
                'https://www.saffronstays.com/properties'
            ]
        },
        {
            'name': 'Stay Elivaas',
            'extractor': StayElivaasExtractor(scraper),
            'collection_urls': [
                'https://www.elivaas.com',
                'https://www.elivaas.com/villas',
                'https://www.elivaas.com/properties'
            ]
        },
        {
            'name': 'The Luxury Signature',
            'extractor': LuxurySignatureExtractor(scraper),
            'collection_urls': [
                'https://www.theluxurysignature.com/'
            ]
        },
        {
            'name': 'The Luxe Nomad',
            'extractor': LuxeNomadExtractor(scraper),
            'collection_urls': [
                'https://theluxenomad.com/'
            ]
        },
        {
            'name': 'Bali Superhost',
            'extractor': BaliSuperhostExtractor(scraper),
            'collection_urls': [
                'https://balisuperhost.com/project/'
            ]
        },
        {
            'name': 'Villa Bali Management',
            'extractor': VillaBaliManagementExtractor(scraper),
            'collection_urls': [
                'https://www.villabalimanagement.com/properties'
            ]
        },
        {
            'name': 'Airbnb – specific host profile',
            'extractor': AirbnbExtractor(scraper),
            'collection_urls': [
                'https://www.airbnb.co.in/users/profile/1462519919033010062?previous_page_name=PdpHomeMarketplace'
            ]
        },
    ]
    
    all_properties = []
    logs = []
    seen_urls = set()  # For deduplication
    
    for supplier in suppliers:
        logger.info(f"Processing {supplier['name']}")
        extractor = supplier['extractor']
        pages_visited = 0
        listings_extracted = 0
        skipped_reasons = []
        
        # Check robots.txt for base URL
        base_url = extractor.base_url
        if not scraper.robots_checker.can_fetch(base_url):
            logger.warning(f"robots.txt disallows scraping {supplier['name']} - skipping")
            logs.append({
                'site': supplier['name'],
                'pages_visited': 0,
                'listings_extracted': 0,
                'skipped_reasons': ['robots.txt disallows scraping']
            })
            continue
        
        for collection_url in supplier['collection_urls']:
            try:
                logger.info(f"  Fetching listings from {collection_url}")
                listing_urls = extractor.extract_listing_urls(collection_url)
                pages_visited += 1
                
                if not listing_urls:
                    skipped_reasons.append(f"No listings found at {collection_url}")
                    logger.warning(f"  No listings found at {collection_url}")
                    continue
                
                logger.info(f"  Found {len(listing_urls)} listing URLs")
                
                for listing_url in listing_urls:
                    # Deduplicate by URL
                    if listing_url in seen_urls:
                        continue
                    seen_urls.add(listing_url)
                    
                    try:
                        property_data = extractor.extract_property_data(listing_url)
                        if property_data and property_data.get('title'):
                            all_properties.append(property_data)
                            listings_extracted += 1
                            pages_visited += 1
                            if listings_extracted % 10 == 0:
                                logger.info(f"  Extracted {listings_extracted} properties so far...")
                    except Exception as e:
                        logger.error(f"  Error extracting property from {listing_url}: {e}")
                        skipped_reasons.append(f"Error extracting {listing_url}: {str(e)}")
                
            except Exception as e:
                logger.error(f"Error processing {supplier['name']} at {collection_url}: {e}")
                skipped_reasons.append(f"Error at {collection_url}: {str(e)}")
        
        logs.append({
            'site': supplier['name'],
            'pages_visited': pages_visited,
            'listings_extracted': listings_extracted,
            'skipped_reasons': skipped_reasons
        })
        
        logger.info(f"Completed {supplier['name']}: {listings_extracted} properties extracted")
    
    # Deduplicate final results by listing_url
    unique_properties = {}
    for prop in all_properties:
        url = prop.get('listing_url')
        if url and url not in unique_properties:
            unique_properties[url] = prop
    
    final_properties = list(unique_properties.values())
    
    # Save results
    with open('villa_database.json', 'w', encoding='utf-8') as f:
        json.dump(final_properties, f, indent=2, ensure_ascii=False)
    
    with open('scraper_log.json', 'w', encoding='utf-8') as f:
        json.dump(logs, f, indent=2, ensure_ascii=False)
    
    logger.info(f"\n{'='*60}")
    logger.info(f"Extraction complete!")
    logger.info(f"Total unique properties extracted: {len(final_properties)}")
    logger.info(f"Results saved to villa_database.json")
    logger.info(f"Logs saved to scraper_log.json")
    logger.info(f"{'='*60}")
    
    # Print summary
    for log in logs:
        logger.info(f"{log['site']}: {log['listings_extracted']} properties, {log['pages_visited']} pages")


if __name__ == '__main__':
    main()

