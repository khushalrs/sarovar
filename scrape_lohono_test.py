#!/usr/bin/env python3
"""Test script for Lohono Stays scraper - testing on Goa page"""

import json
import logging
import re
import requests
import time
from pathlib import Path
from urllib.parse import urlparse
from scraper import WebScraper
from extractors import LohonoStaysExtractor

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('lohono_test.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Base directory for images
BASE_IMAGE_DIR = Path("lohono villa images")

IMAGE_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
}


def sanitize_filename(name: str) -> str:
    """Sanitize filename to remove invalid characters"""
    name = re.sub(r'[<>:"/\\|?*]', '_', name)
    name = re.sub(r'\s+', '_', name)
    name = name.strip('._')
    if len(name) > 200:
        name = name[:200]
    return name


def get_image_extension(url: str) -> str:
    """Get image extension from URL"""
    parsed = urlparse(url)
    path = parsed.path.lower()
    if path.endswith('.jpg') or path.endswith('.jpeg'):
        return '.jpg'
    elif path.endswith('.png'):
        return '.png'
    elif path.endswith('.webp'):
        return '.webp'
    elif path.endswith('.gif'):
        return '.gif'
    else:
        return '.jpg'


def download_image(url: str, filepath: Path, timeout: int = 30) -> bool:
    """Download a single image"""
    try:
        if url.startswith('data:'):
            return False
        response = requests.get(url, headers=IMAGE_HEADERS, timeout=timeout, stream=True)
        response.raise_for_status()
        content_type = response.headers.get('content-type', '')
        if not content_type.startswith('image/'):
            return False
        with open(filepath, 'wb') as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)
        return True
    except Exception as e:
        logger.debug(f"    Error downloading image: {e}")
        return False


def download_villa_images(property_data: dict, base_dir: Path) -> dict:
    """Download all images for a single villa"""
    villa_name = property_data.get('title') or property_data.get('listing_id', 'unknown')
    villa_name = sanitize_filename(villa_name)
    villa_dir = base_dir / villa_name
    villa_dir.mkdir(parents=True, exist_ok=True)
    
    stats = {'total_images': 0, 'downloaded': 0, 'failed': 0, 'skipped': 0}
    
    image_urls = []
    cover_url = property_data.get('cover_image_url')
    if cover_url:
        image_urls.append(('cover', cover_url))
    
    gallery_urls = property_data.get('image_gallery_urls', [])
    for idx, url in enumerate(gallery_urls, 1):
        if url != cover_url and url:
            image_urls.append((f'gallery_{idx:02d}', url))
    
    stats['total_images'] = len(image_urls)
    if not image_urls:
        return stats
    
    seen_urls = set()
    for img_type, url in image_urls:
        if url in seen_urls or not url:
            stats['skipped'] += 1
            continue
        seen_urls.add(url)
        
        ext = get_image_extension(url)
        filename = f"{img_type}{ext}"
        filepath = villa_dir / filename
        
        if filepath.exists():
            stats['skipped'] += 1
            continue
        
        if download_image(url, filepath):
            stats['downloaded'] += 1
        else:
            stats['failed'] += 1
            if filepath.exists():
                filepath.unlink()
        time.sleep(0.1)
    
    return stats


def main():
    logger.info("="*60)
    logger.info("Lohono Stays Test Scraper - Goa Page")
    logger.info("="*60)
    
    scraper = WebScraper()
    extractor = LohonoStaysExtractor(scraper)
    
    # Test URL - Goa page
    test_url = 'https://www.lohono.com/villas/india/goa'
    logger.info(f"Testing on: {test_url}")
    
    # Get listing URLs
    logger.info("Fetching listing URLs...")
    listing_urls = extractor.extract_listing_urls(test_url)
    logger.info(f"Found {len(listing_urls)} listing URLs")
    
    if not listing_urls:
        logger.error("No listing URLs found. Exiting.")
        return
    
    # Show first few URLs
    logger.info("\nFirst 5 listing URLs:")
    for i, url in enumerate(listing_urls[:5], 1):
        logger.info(f"  {i}. {url}")
    
    # Test extraction on first property
    if listing_urls:
        test_listing_url = listing_urls[0]
        logger.info(f"\n{'='*60}")
        logger.info(f"Testing extraction on first property: {test_listing_url}")
        logger.info(f"{'='*60}")
        
        try:
            property_data = extractor.extract_property_data(test_listing_url)
            
            if property_data:
                logger.info("\nExtracted Property Data:")
                logger.info(f"  Title: {property_data.get('title', 'N/A')}")
                logger.info(f"  Location: {property_data.get('city_or_area', 'N/A')}, {property_data.get('region', 'N/A')}")
                logger.info(f"  Max Guests: {property_data.get('max_guests', 'N/A')}")
                logger.info(f"  Bedrooms: {property_data.get('bedrooms', 'N/A')}")
                logger.info(f"  Bathrooms: {property_data.get('bathrooms', 'N/A')}")
                logger.info(f"  Price: {property_data.get('price_from_per_night', 'N/A')} {property_data.get('currency', '')}")
                logger.info(f"  Images: {len(property_data.get('image_gallery_urls', []))} found")
                logger.info(f"  Amenities: {len(property_data.get('amenities', []))} found")
                
                # Download images
                BASE_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
                logger.info(f"\nDownloading images to: {BASE_IMAGE_DIR}")
                img_stats = download_villa_images(property_data, BASE_IMAGE_DIR)
                logger.info(f"  ✓ {img_stats['downloaded']}/{img_stats['total_images']} images downloaded")
                if img_stats['failed'] > 0:
                    logger.warning(f"  ✗ {img_stats['failed']} images failed")
                
                # Save test result
                with open('lohono_test_result.json', 'w', encoding='utf-8') as f:
                    json.dump(property_data, f, indent=2, ensure_ascii=False)
                logger.info(f"\nFull data saved to lohono_test_result.json")
            else:
                logger.error("Failed to extract property data")
                
        except Exception as e:
            logger.error(f"Error extracting property: {e}", exc_info=True)
    
    logger.info("\n" + "="*60)
    logger.info("Test complete!")
    logger.info("="*60)

if __name__ == '__main__':
    main()
