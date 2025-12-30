#!/usr/bin/env python3
"""Enhanced scraper for Lohono Stays - scrape all properties"""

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
        logging.FileHandler('lohono_enhanced_scrape.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Base directory for images
BASE_IMAGE_DIR = Path("lohono villa images")

# Headers for image requests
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
        # Skip data URLs
        if url.startswith('data:'):
            return False
            
        response = requests.get(url, headers=IMAGE_HEADERS, timeout=timeout, stream=True)
        response.raise_for_status()
        
        content_type = response.headers.get('content-type', '')
        if not content_type.startswith('image/'):
            logger.warning(f"    URL does not appear to be an image: {url[:50]}...")
            return False
        
        with open(filepath, 'wb') as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)
        
        return True
    except Exception as e:
        logger.debug(f"    Error downloading {url[:50]}...: {e}")
        return False


def download_villa_images(property_data: dict, base_dir: Path) -> dict:
    """Download all images for a single villa to its own folder"""
    villa_name = property_data.get('title') or property_data.get('listing_id', 'unknown')
    villa_name = sanitize_filename(villa_name)
    
    # Create folder for this villa
    villa_dir = base_dir / villa_name
    villa_dir.mkdir(parents=True, exist_ok=True)
    
    stats = {
        'villa_name': villa_name,
        'villa_folder': str(villa_dir),
        'total_images': 0,
        'downloaded': 0,
        'failed': 0,
        'skipped': 0
    }
    
    image_urls = []
    
    # Add cover image
    cover_url = property_data.get('cover_image_url')
    if cover_url:
        image_urls.append(('cover', cover_url))
    
    # Add gallery images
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
        
        # Small delay to be respectful
        time.sleep(0.1)
    
    return stats


def main():
    logger.info("="*60)
    logger.info("Lohono Stays Enhanced Scraper")
    logger.info("="*60)
    
    scraper = WebScraper()
    extractor = LohonoStaysExtractor(scraper)
    
    # Collection URLs for different locations
    collection_urls = [
        'https://www.lohono.com/villas/india/goa',
        'https://www.lohono.com/villas/india/srinagar',
        'https://www.lohono.com/villas/india/jimcorbett',
        'https://www.lohono.com/villas/india/alibaug',
        'https://www.lohono.com/villas/india/lonavala',
        'https://www.lohono.com/villas/india/mussoorie',
        'https://www.lohono.com/villas/india/mahabaleshwar',
        'https://www.lohono.com/villas/india/karjat',
        'https://www.lohono.com/villas/india/coonoor',
        'https://www.lohono.com/villas/india/coorg',
        'https://www.lohono.com/villas/maldives/maldives',
        'https://www.lohono.com/villas/indonesia/bali',
        'https://www.lohono.com/villas/thailand/phuket',
    ]
    
    # Get all listing URLs from all collection pages
    logger.info("Fetching listing URLs from collection pages...")
    all_listing_urls = []
    seen_urls = set()
    
    for collection_url in collection_urls:
        try:
            logger.info(f"Fetching from: {collection_url}")
            listing_urls = extractor.extract_listing_urls(collection_url)
            logger.info(f"  Found {len(listing_urls)} listing URLs")
            
            for url in listing_urls:
                # Remove query parameters for deduplication
                clean_url = url.split('?')[0]
                if clean_url not in seen_urls:
                    seen_urls.add(clean_url)
                    all_listing_urls.append(clean_url)
        except Exception as e:
            logger.error(f"Error fetching from {collection_url}: {e}")
            continue
    
    logger.info(f"\nTotal unique listing URLs found: {len(all_listing_urls)}")
    
    if not all_listing_urls:
        logger.error("No listing URLs found. Exiting.")
        return
    
    # Extract property data
    properties = []
    total = len(all_listing_urls)
    
    logger.info(f"\nStarting extraction of {total} properties...")
    logger.info("-" * 60)
    
    # Create images directory
    BASE_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    logger.info(f"Images will be saved to: {BASE_IMAGE_DIR}")
    logger.info("-" * 60)
    
    # Image download statistics
    image_stats = {
        'total_downloaded': 0,
        'total_failed': 0,
        'total_skipped': 0
    }
    
    for idx, listing_url in enumerate(all_listing_urls, 1):
        try:
            logger.info(f"[{idx}/{total}] Extracting: {listing_url}")
            property_data = extractor.extract_property_data(listing_url)
            
            if property_data and property_data.get('title'):
                properties.append(property_data)
                logger.info(f"  ✓ Extracted: {property_data.get('title', 'N/A')}")
                logger.info(f"    Location: {property_data.get('city_or_area', 'N/A')}, {property_data.get('region', 'N/A')}")
                logger.info(f"    Price: {property_data.get('price_from_per_night', 'N/A')} {property_data.get('currency', '')}")
                
                # Download images to villa-specific folder
                if property_data.get('image_gallery_urls') or property_data.get('cover_image_url'):
                    logger.info(f"    Downloading images to villa folder...")
                    img_stats = download_villa_images(property_data, BASE_IMAGE_DIR)
                    image_stats['total_downloaded'] += img_stats['downloaded']
                    image_stats['total_failed'] += img_stats['failed']
                    image_stats['total_skipped'] += img_stats['skipped']
                    logger.info(f"    ✓ {img_stats['downloaded']}/{img_stats['total_images']} images saved to: {img_stats['villa_folder']}")
            else:
                logger.warning(f"  ✗ Failed to extract data")
                
        except Exception as e:
            logger.error(f"  ✗ Error extracting {listing_url}: {e}")
            continue
        
        # Save progress every 50 properties
        if idx % 50 == 0:
            logger.info(f"\nProgress: {idx}/{total} ({idx*100//total}%)")
            logger.info(f"  Extracted {len(properties)} properties so far...")
            # Save intermediate results
            with open('lohono_properties_enhanced_partial.json', 'w', encoding='utf-8') as f:
                json.dump(properties, f, indent=2, ensure_ascii=False)
    
    # Final save
    output_file = 'lohono_properties_enhanced.json'
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(properties, f, indent=2, ensure_ascii=False)
    
    logger.info("\n" + "="*60)
    logger.info("Extraction complete!")
    logger.info(f"Total properties extracted: {len(properties)}")
    logger.info(f"Results saved to {output_file}")
    logger.info("="*60)
    
    # Summary statistics
    properties_with_images = sum(1 for p in properties if p.get('image_gallery_urls'))
    properties_with_price = sum(1 for p in properties if p.get('price_from_per_night'))
    properties_with_max_guests = sum(1 for p in properties if p.get('max_guests'))
    properties_with_bedrooms = sum(1 for p in properties if p.get('bedrooms'))
    properties_with_bathrooms = sum(1 for p in properties if p.get('bathrooms'))
    properties_with_amenities = sum(1 for p in properties if p.get('amenities'))
    properties_with_description = sum(1 for p in properties if p.get('full_description_html'))
    
    logger.info("\nSummary:")
    logger.info(f"  Properties with images: {properties_with_images}/{len(properties)}")
    logger.info(f"  Properties with price: {properties_with_price}/{len(properties)}")
    logger.info(f"  Properties with max_guests: {properties_with_max_guests}/{len(properties)}")
    logger.info(f"  Properties with bedrooms: {properties_with_bedrooms}/{len(properties)}")
    logger.info(f"  Properties with bathrooms: {properties_with_bathrooms}/{len(properties)}")
    logger.info(f"  Properties with amenities: {properties_with_amenities}/{len(properties)}")
    logger.info(f"  Properties with description: {properties_with_description}/{len(properties)}")
    
    logger.info("\nImage Download Summary:")
    logger.info(f"  Successfully downloaded: {image_stats['total_downloaded']} images")
    logger.info(f"  Failed: {image_stats['total_failed']} images")
    logger.info(f"  Skipped (duplicates/existing): {image_stats['total_skipped']} images")
    logger.info(f"\n  Folder structure:")
    logger.info(f"    {BASE_IMAGE_DIR}/")
    logger.info(f"      ├── Villa Name 1/")
    logger.info(f"      │   ├── cover.jpg")
    logger.info(f"      │   ├── gallery_01.jpg")
    logger.info(f"      │   └── ...")
    logger.info(f"      ├── Villa Name 2/")
    logger.info(f"      └── ...")
    logger.info(f"\n  Full path: {BASE_IMAGE_DIR.absolute()}")

if __name__ == '__main__':
    main()
