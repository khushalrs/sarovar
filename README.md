# Villa Database Scraper

A web scraping tool that extracts structured villa property data from multiple suppliers while respecting robots.txt and terms of service.

## Features

- **Respects robots.txt**: Automatically checks and respects each site's robots.txt file
- **Multiple Suppliers**: Supports 9 different villa suppliers across India, Bali, and Thailand
- **Structured Data Extraction**: Extracts comprehensive property information including:
  - Basic details (title, description, location)
  - Property specifications (bedrooms, bathrooms, guests)
  - Amenities and features
  - Pricing information
  - Image URLs
  - Policies and rules
- **Deduplication**: Automatically deduplicates properties by listing URL
- **Comprehensive Logging**: Tracks progress and issues for each supplier

## Suppliers Supported

### India
1. **Stay Vista** (stayvista.com)
2. **Lohono Stays** (lohono.com)
3. **Saffron Stays** (saffronstays.com)
4. **Stay Elivaas** (elivaas.com)

### Bali & Thailand
5. **The Luxury Signature** (theluxurysignature.com)
6. **The Luxe Nomad** (theluxenomad.com)
7. **Bali Superhost** (balisuperhost.com)
8. **Villa Bali Management** (villabalimanagement.com)
9. **Airbnb** (specific host profile)

## Installation

1. Install Python 3.8 or higher

2. Install required packages:
```bash
pip install -r requirements.txt
```

## Usage

Run the scraper:
```bash
python scraper.py
```

The scraper will:
1. Check robots.txt for each supplier
2. Crawl public listing pages
3. Extract property data from each listing
4. Save results to `villa_database.json`
5. Save logs to `scraper_log.json`

## Output Format

The scraper generates a JSON file (`villa_database.json`) with an array of property objects. Each property includes:

```json
{
  "supplier_name": "Stay Vista",
  "supplier_website": "stayvista.com",
  "listing_url": "https://www.stayvista.com/villa/example",
  "listing_id": "example",
  "title": "Luxury Villa in Goa",
  "short_description": "Beautiful 4-bedroom villa...",
  "full_description_html": "<p>Full description...</p>",
  "country": "India",
  "region": "Goa",
  "city_or_area": "Candolim",
  "exact_address": null,
  "latitude": null,
  "longitude": null,
  "max_guests": 8,
  "bedrooms": 4,
  "bathrooms": 4,
  "property_type": "villa",
  "pool": true,
  "beachfront": false,
  "staff_included": true,
  "meals_included": "Breakfast included",
  "amenities": ["WiFi", "AC", "Private pool"],
  "tags": [],
  "check_in_time": "15:00",
  "check_out_time": "11:00",
  "currency": "INR",
  "price_from_per_night": 75000,
  "pricing_notes": null,
  "minimum_stay_nights": 3,
  "cancellation_policy_summary": null,
  "cover_image_url": "https://example.com/image.jpg",
  "image_gallery_urls": ["https://example.com/image1.jpg", "..."]
}
```

## Logging

The scraper generates two log files:

1. **scraper.log**: Detailed execution log with timestamps
2. **scraper_log.json**: Summary log with statistics per supplier:
   ```json
   {
     "site": "Stay Vista",
     "pages_visited": 150,
     "listings_extracted": 120,
     "skipped_reasons": []
   }
   ```

## Important Notes

- **Respects robots.txt**: If a site disallows scraping, it will be skipped automatically
- **Public Data Only**: Only extracts data from publicly accessible pages
- **No Bypassing**: Does not attempt to bypass logins, paywalls, or captchas
- **Image URLs Only**: Stores image URLs, not binary image data
- **Rate Limiting**: Includes delays between requests to be respectful
- **Deduplication**: Properties are deduplicated by listing URL

## Customization

To customize the scraper:

1. **Add new suppliers**: Create a new extractor class in `extractors.py` inheriting from `BaseExtractor`
2. **Modify extraction logic**: Update the `extract_property_data()` method in the relevant extractor
3. **Adjust selectors**: Update CSS selectors in extractors to match site structure changes

## Troubleshooting

- **No listings found**: The site structure may have changed. Check the site manually and update selectors in the extractor
- **robots.txt blocking**: Some sites disallow scraping. This is logged and the site is skipped
- **Rate limiting**: If you encounter rate limiting, increase the delay in `WebScraper.delay`

## Legal and Ethical Considerations

- Always respect each website's terms of service
- Only scrape publicly accessible data
- Do not overload servers with requests
- Use the data responsibly and in compliance with applicable laws

## License

This tool is for educational and research purposes. Users are responsible for ensuring their use complies with applicable laws and website terms of service.


