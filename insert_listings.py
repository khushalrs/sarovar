import json
import psycopg2

# Adjust if your file is elsewhere
JSON_PATH = "clean_listings.json"

def main():
    # Connect to local Postgres 'villas' DB
    # This should work if your macOS user = DB user (khushalsharma)
    conn = psycopg2.connect(dbname="villas")
    cur = conn.cursor()

    with open(JSON_PATH, "r") as f:
        listings = json.load(f)

    for l in listings:
        cur.execute(
            """
            INSERT INTO listings (
                supplier_name,
                supplier_website,
                listing_url,
                listing_id,
                title,
                short_description,
                full_description_text,
                country,
                region,
                city_or_area,
                exact_address,
                latitude,
                longitude,
                max_guests,
                bedrooms,
                bathrooms,
                property_type,
                pool,
                beachfront,
                staff_included,
                meals_included,
                check_in_time,
                check_out_time,
                currency,
                price_from_per_night,
                pricing_notes,
                minimum_stay_nights,
                cancellation_policy_summary,
                cover_image_url,
                image_gallery_urls,
                amenities_clean,
                rating,
                review_count,
                tag_labels
            )
            VALUES (
                %(supplier_name)s,
                %(supplier_website)s,
                %(listing_url)s,
                %(listing_id)s,
                %(title)s,
                %(short_description)s,
                %(full_description_text)s,
                %(country)s,
                %(region)s,
                %(city_or_area)s,
                %(exact_address)s,
                %(latitude)s,
                %(longitude)s,
                %(max_guests)s,
                %(bedrooms)s,
                %(bathrooms)s,
                %(property_type)s,
                %(pool)s,
                %(beachfront)s,
                %(staff_included)s,
                %(meals_included)s,
                %(check_in_time)s,
                %(check_out_time)s,
                %(currency)s,
                %(price_from_per_night)s,
                %(pricing_notes)s,
                %(minimum_stay_nights)s,
                %(cancellation_policy_summary)s,
                %(cover_image_url)s,
                %(image_gallery_urls)s,
                %(amenities_clean)s,
                %(rating)s,
                %(review_count)s,
                %(tag_labels)s
            );
            """,
            l,
        )

    conn.commit()
    cur.close()
    conn.close()
    print(f"Inserted {len(listings)} listings")

if __name__ == "__main__":
    main()
