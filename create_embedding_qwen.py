import psycopg2
from sentence_transformers import SentenceTransformer
import torch

DB_NAME = "villas"
MODEL_NAME = "Qwen/Qwen3-Embedding-0.6B"


def bool_to_text(name, value):
    """Turn booleans into simple natural language."""
    if value is True:
        return f"{name}: yes."
    if value is False:
        return f"{name}: no."
    return ""


def build_listing_text(row: dict) -> str:
    """
    Build a single combined text string that represents the whole listing:
    - identity (title, summary)
    - location
    - capacity (bedrooms, bathrooms, max guests, property type)
    - key booleans (pool, beachfront, staff, meals)
    - amenities
    - pricing & rules
    - quality signals (rating, reviews, tags)
    - long-form description (truncated)
    """
    parts = []

    # 1. Basic identity
    title = row.get("title")
    if title:
        parts.append(f"Title: {title}.")

    short_description = row.get("short_description")
    if short_description:
        parts.append(f"Summary: {short_description}")

    # 2. Location
    loc_bits = []
    city_or_area = row.get("city_or_area")
    region = row.get("region")
    country = row.get("country")

    if city_or_area:
        loc_bits.append(city_or_area)
    if region:
        loc_bits.append(region)
    if country:
        loc_bits.append(country)
    if loc_bits:
        parts.append("Location: " + ", ".join(loc_bits) + ".")

    # 3. Capacity & layout
    cap_bits = []
    bedrooms = row.get("bedrooms")
    bathrooms = row.get("bathrooms")
    max_guests = row.get("max_guests")
    property_type = row.get("property_type")

    if bedrooms is not None:
        cap_bits.append(f"{bedrooms} bedrooms")
    if bathrooms is not None:
        cap_bits.append(f"{bathrooms} bathrooms")
    if max_guests is not None:
        cap_bits.append(f"accommodates up to {max_guests} guests")
    if property_type:
        cap_bits.append(f"property type: {property_type}")
    if cap_bits:
        parts.append("Layout & capacity: " + ", ".join(cap_bits) + ".")

    # 4. Key features / booleans
    pool = row.get("pool")
    beachfront = row.get("beachfront")
    staff_included = row.get("staff_included")
    meals_included = row.get("meals_included")

    parts.append(bool_to_text("Private pool", pool))
    parts.append(bool_to_text("Beachfront", beachfront))
    parts.append(bool_to_text("Staff included", staff_included))
    if meals_included:
        parts.append(f"Meals: {meals_included}.")

    # 5. Amenities
    amenities_clean = row.get("amenities_clean") or []
    if amenities_clean:
        parts.append("Amenities: " + ", ".join(amenities_clean) + ".")

    # 6. Pricing & rules
    currency = row.get("currency")
    price_from_per_night = row.get("price_from_per_night")
    minimum_stay_nights = row.get("minimum_stay_nights")
    check_in_time = row.get("check_in_time")
    check_out_time = row.get("check_out_time")

    if currency and price_from_per_night is not None:
        parts.append(
            f"Indicative price from {price_from_per_night} {currency} per night."
        )
    if minimum_stay_nights is not None:
        parts.append(f"Minimum stay: {minimum_stay_nights} nights.")
    if check_in_time or check_out_time:
        parts.append(
            f"Check-in: {check_in_time or 'N/A'}, "
            f"Check-out: {check_out_time or 'N/A'}."
        )

    # 7. Quality signals
    rating = row.get("rating")
    review_count = row.get("review_count")
    tag_labels = row.get("tag_labels") or []

    if rating is not None:
        parts.append(f"Rating: {rating} stars.")
    if review_count is not None:
        parts.append(f"Based on {review_count} reviews.")
    if tag_labels:
        parts.append("Tags: " + ", ".join(tag_labels) + ".")

    # 8. Long-form description (truncate to avoid crazy-long prompts)
    full_description_text = row.get("full_description_text")
    if full_description_text:
        # You can adjust the limit; 3000 chars is usually plenty
        parts.append("Description: " + full_description_text[:3000])

    # Join everything into one text block
    text = "\n".join(p for p in parts if p and p.strip())
    return text


def main():
    # Choose device (M3 → 'mps' is usually available)
    if torch.backends.mps.is_available():
        device = "mps"
    else:
        device = "cpu"
    print("Using device:", device)

    # Load model
    model = SentenceTransformer(MODEL_NAME, device=device)

    # Connect to Postgres
    conn = psycopg2.connect(dbname=DB_NAME)
    conn.autocommit = False
    cur = conn.cursor()

    # Fetch listings that don't have an embedding yet
    cur.execute(
        """
        SELECT id,
               title,
               short_description,
               full_description_text,
               country,
               region,
               city_or_area,
               amenities_clean,
               bedrooms,
               bathrooms,
               max_guests,
               property_type,
               pool,
               beachfront,
               staff_included,
               meals_included,
               currency,
               price_from_per_night,
               minimum_stay_nights,
               check_in_time,
               check_out_time,
               rating,
               review_count,
               tag_labels
        FROM listings
        WHERE description_embedding IS NULL
        """
    )
    rows = cur.fetchall()
    colnames = [d[0] for d in cur.description]

    print("Rows to embed:", len(rows))

    for idx, row in enumerate(rows, start=1):
        data = dict(zip(colnames, row))
        text = build_listing_text(data)

        if not text.strip():
            continue

        # Get embedding (normalized for cosine similarity)
        emb = model.encode(text, normalize_embeddings=True)
        emb_list = emb.tolist()

        # pgvector literal: "[v1,v2,...]"
        emb_str = "[" + ",".join(str(x) for x in emb_list) + "]"

        cur.execute(
            """
            UPDATE listings
            SET description_embedding = %s::vector
            WHERE id = %s
            """,
            (emb_str, data["id"]),
        )

        if idx % 10 == 0:
            print(f"Embedded {idx}/{len(rows)} listings...")

    conn.commit()
    cur.close()
    conn.close()
    print("Done embedding all listings.")


if __name__ == "__main__":
    main()
