#!/usr/bin/env python3
"""Re-scrape Stay Vista with enhanced extraction"""

import json
import logging
from scraper import WebScraper
from extractors import StayVistaExtractor

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('stayvista_enhanced_scrape.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

def main():
    logger.info("="*60)
    logger.info("Stay Vista Enhanced Scraper")
    logger.info("="*60)
    
    scraper = WebScraper()
    extractor = StayVistaExtractor(scraper)
    
    # Get all listing URLs from sitemaps
    logger.info("Fetching listing URLs from sitemaps...")
    listing_urls = extractor.extract_listing_urls('https://www.stayvista.com')
    logger.info(f"Found {len(listing_urls)} listing URLs")
    
    if not listing_urls:
        logger.error("No listing URLs found. Exiting.")
        return
    
    # Extract property data
    properties = []
    total = len(listing_urls)
    
    logger.info(f"\nStarting extraction of {total} properties...")
    logger.info("-" * 60)
    
    for idx, listing_url in enumerate(listing_urls, 1):
        try:
            logger.info(f"[{idx}/{total}] Extracting: {listing_url}")
            property_data = extractor.extract_property_data(listing_url)
            
            if property_data:
                properties.append(property_data)
                logger.info(f"  ✓ Extracted: {property_data.get('title', 'N/A')}")
            else:
                logger.warning(f"  ✗ Failed to extract data")
                
        except Exception as e:
            logger.error(f"  ✗ Error extracting {listing_url}: {e}")
            continue
        
        # Save progress every 100 properties
        if idx % 100 == 0:
            logger.info(f"\nProgress: {idx}/{total} ({idx*100//total}%)")
            logger.info(f"  Extracted {len(properties)} properties so far...")
            # Save intermediate results
            with open('stayvista_properties_enhanced_partial.json', 'w', encoding='utf-8') as f:
                json.dump(properties, f, indent=2, ensure_ascii=False)
    
    # Final save
    output_file = 'stayvista_properties_enhanced.json'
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

if __name__ == '__main__':
    main()


