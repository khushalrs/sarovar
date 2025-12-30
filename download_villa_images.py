#!/usr/bin/env python3
"""Download all villa images from Stay Vista properties JSON"""

import json
import os
import re
import requests
import logging
from pathlib import Path
from urllib.parse import urlparse
from typing import List, Optional

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('download_images.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Base directory for images
BASE_DIR = Path("/Users/mainaksaha/Desktop/MASTERS/Project/sarovar/stayvista villa images")

# Headers for requests
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
}


def sanitize_filename(name: str) -> str:
    """Sanitize filename to remove invalid characters"""
    # Remove or replace invalid characters for filenames
    name = re.sub(r'[<>:"/\\|?*]', '_', name)
    name = re.sub(r'\s+', '_', name)  # Replace spaces with underscores
    name = name.strip('._')  # Remove leading/trailing dots and underscores
    # Limit length
    if len(name) > 200:
        name = name[:200]
    return name


def get_image_extension(url: str) -> str:
    """Get image extension from URL or content type"""
    parsed = urlparse(url)
    path = parsed.path.lower()
    
    # Try to get extension from URL
    if path.endswith('.jpg') or path.endswith('.jpeg'):
        return '.jpg'
    elif path.endswith('.png'):
        return '.png'
    elif path.endswith('.webp'):
        return '.webp'
    elif path.endswith('.gif'):
        return '.gif'
    else:
        # Default to jpg
        return '.jpg'


def download_image(url: str, filepath: Path, timeout: int = 30) -> bool:
    """Download a single image"""
    try:
        response = requests.get(url, headers=HEADERS, timeout=timeout, stream=True)
        response.raise_for_status()
        
        # Check if it's actually an image
        content_type = response.headers.get('content-type', '')
        if not content_type.startswith('image/'):
            logger.warning(f"  URL does not appear to be an image: {url}")
            return False
        
        # Write to file
        with open(filepath, 'wb') as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)
        
        return True
    except requests.exceptions.RequestException as e:
        logger.error(f"  Error downloading {url}: {e}")
        return False
    except Exception as e:
        logger.error(f"  Unexpected error downloading {url}: {e}")
        return False


def download_villa_images(property_data: dict, base_dir: Path) -> dict:
    """Download all images for a single villa"""
    villa_name = property_data.get('title') or property_data.get('listing_id', 'unknown')
    villa_name = sanitize_filename(villa_name)
    
    # Create villa directory
    villa_dir = base_dir / villa_name
    villa_dir.mkdir(parents=True, exist_ok=True)
    
    stats = {
        'villa_name': villa_name,
        'total_images': 0,
        'downloaded': 0,
        'failed': 0,
        'skipped': 0
    }
    
    # Collect all image URLs
    image_urls = []
    
    # Add cover image
    cover_url = property_data.get('cover_image_url')
    if cover_url:
        image_urls.append(('cover', cover_url))
    
    # Add gallery images
    gallery_urls = property_data.get('image_gallery_urls', [])
    for idx, url in enumerate(gallery_urls, 1):
        # Skip if it's the same as cover image
        if url != cover_url:
            image_urls.append((f'gallery_{idx}', url))
    
    stats['total_images'] = len(image_urls)
    
    if not image_urls:
        logger.warning(f"  No images found for {villa_name}")
        return stats
    
    logger.info(f"  Downloading {len(image_urls)} images for: {villa_name}")
    
    # Download each image
    seen_urls = set()
    for img_type, url in image_urls:
        # Skip duplicates
        if url in seen_urls:
            stats['skipped'] += 1
            continue
        seen_urls.add(url)
        
        # Get file extension
        ext = get_image_extension(url)
        
        # Create filename
        if img_type == 'cover':
            filename = f"cover{ext}"
        else:
            filename = f"{img_type}{ext}"
        
        filepath = villa_dir / filename
        
        # Skip if already exists
        if filepath.exists():
            logger.debug(f"    Skipping (already exists): {filename}")
            stats['skipped'] += 1
            continue
        
        # Download image
        if download_image(url, filepath):
            stats['downloaded'] += 1
            logger.debug(f"    ✓ Downloaded: {filename}")
        else:
            stats['failed'] += 1
            # Remove failed file if created
            if filepath.exists():
                filepath.unlink()
    
    return stats


def main():
    json_file = Path("stayvista_properties_enhanced.json")
    
    if not json_file.exists():
        logger.error(f"JSON file not found: {json_file}")
        return
    
    logger.info("="*60)
    logger.info("Stay Vista Image Downloader")
    logger.info("="*60)
    logger.info(f"Reading properties from: {json_file}")
    
    # Load JSON
    try:
        with open(json_file, 'r', encoding='utf-8') as f:
            properties = json.load(f)
    except Exception as e:
        logger.error(f"Error reading JSON file: {e}")
        return
    
    logger.info(f"Found {len(properties)} properties")
    logger.info(f"Images will be saved to: {BASE_DIR}")
    logger.info("-"*60)
    
    # Create base directory
    BASE_DIR.mkdir(parents=True, exist_ok=True)
    
    # Process each property
    total_stats = {
        'total_villas': len(properties),
        'villas_processed': 0,
        'total_images': 0,
        'total_downloaded': 0,
        'total_failed': 0,
        'total_skipped': 0
    }
    
    for idx, property_data in enumerate(properties, 1):
        try:
            logger.info(f"[{idx}/{len(properties)}] Processing: {property_data.get('title', 'Unknown')}")
            
            stats = download_villa_images(property_data, BASE_DIR)
            
            # Update totals
            total_stats['villas_processed'] += 1
            total_stats['total_images'] += stats['total_images']
            total_stats['total_downloaded'] += stats['downloaded']
            total_stats['total_failed'] += stats['failed']
            total_stats['total_skipped'] += stats['skipped']
            
            logger.info(f"  ✓ {stats['downloaded']}/{stats['total_images']} images downloaded")
            if stats['failed'] > 0:
                logger.warning(f"  ✗ {stats['failed']} images failed")
            
        except Exception as e:
            logger.error(f"  Error processing property {idx}: {e}")
            continue
        
        # Progress update every 50 properties
        if idx % 50 == 0:
            logger.info(f"\nProgress: {idx}/{len(properties)} ({idx*100//len(properties)}%)")
            logger.info(f"  Downloaded: {total_stats['total_downloaded']} images")
            logger.info(f"  Failed: {total_stats['total_failed']} images")
            logger.info("-"*60)
    
    # Final summary
    logger.info("\n" + "="*60)
    logger.info("Download Complete!")
    logger.info("="*60)
    logger.info(f"Villas processed: {total_stats['villas_processed']}/{total_stats['total_villas']}")
    logger.info(f"Total images found: {total_stats['total_images']}")
    logger.info(f"Successfully downloaded: {total_stats['total_downloaded']}")
    logger.info(f"Failed: {total_stats['total_failed']}")
    logger.info(f"Skipped (duplicates/existing): {total_stats['total_skipped']}")
    logger.info(f"\nImages saved to: {BASE_DIR}")
    logger.info("="*60)


if __name__ == '__main__':
    main()

