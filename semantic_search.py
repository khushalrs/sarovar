import re
import os
from dataclasses import dataclass
from typing import Optional, List, Tuple

import psycopg2
from psycopg2 import sql
from sentence_transformers import SentenceTransformer
import torch

from dotenv import load_dotenv

# Load variables from .env file
load_dotenv()

DB_NAME = os.getenv("DB_NAME", "villas")
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", "5432"))
DB_USER = os.getenv("DB_USER", "")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")


def get_connection():
    return psycopg2.connect(
        dbname=DB_NAME,
        host=DB_HOST,
        port=DB_PORT,
        user=DB_USER,
        password=DB_PASSWORD,
    )
MODEL_NAME = "Qwen/Qwen3-Embedding-0.6B"


# =========================
# Dataclasses / Types
# =========================

@dataclass
class QueryFilters:
    city_or_area: Optional[str] = None
    region: Optional[str] = None
    country: Optional[str] = "India"
    min_bedrooms: Optional[int] = None
    min_guests: Optional[int] = None
    pool_required: bool = False
    beachfront_required: bool = False
    max_price_per_night: Optional[float] = None


@dataclass
class ListingResult:
    id: int
    title: str
    region: str
    city_or_area: str
    max_guests: int
    bedrooms: int
    pool: bool
    price_from_per_night: Optional[float]
    rating: Optional[float]
    listing_url: Optional[str]
    cover_image_url: Optional[str]
    distance: float


# =========================
# Model helpers
# =========================

def get_device() -> str:
    return "mps" if torch.backends.mps.is_available() else "cpu"


# Load model once (good enough for script / small API)
_device = get_device()
print("Using device:", _device)
_model = SentenceTransformer(MODEL_NAME, device=_device)


def get_query_embedding(text: str) -> List[float]:
    emb = _model.encode(text, normalize_embeddings=True)
    return emb.tolist()


def vector_to_str(vec: List[float]) -> str:
    """Convert list[float] -> '[v1,v2,...]' string for pgvector."""
    return "[" + ",".join(str(x) for x in vec) + "]"


# =========================
# Query parsing
# =========================

def parse_filters_from_query(q: str) -> QueryFilters:
    """
    Simple, rule-based parsing for:
    - bedrooms: "3 bedroom", "4 bhk", "4-bed"
    - guests: "7 guests", "for 7 or more guests", "for 8 people"
    - pool / beachfront
    - budget in INR: "budget 70k", "under 50k", "upto 3 lakh"
    - location:
        - treat 'Goa' as REGION
        - treat common Goa localities (Candolim, Baga, etc.) as city_or_area
    """
    text = q.lower()
    f = QueryFilters()

    # --- Bedrooms ---
    m = re.search(r'(\d+)\s*(bed(room)?|bhk|br|bedrooms?)', text)
    if m:
        f.min_bedrooms = int(m.group(1))

    # --- Guests (handle "7 guests", "7 or more guests", "7+ guests") ---
    m = re.search(
        r'(\d+)\s*(?:\+|plus|or more)?\s*(guest|guests|people|persons?|pax)',
        text
    )
    if m:
        f.min_guests = int(m.group(1))

    # --- Pool / beachfront ---
    if "pool" in text:
        f.pool_required = True
    if (
        "beachfront" in text
        or "beach front" in text
        or "on the beach" in text
        or "beach facing" in text
    ):
        f.beachfront_required = True

    # --- Budget (INR, heuristic) ---
    m = re.search(
        r'(?:budget|under|upto|up to|less than)\s*([0-9,]+)\s*(k|lakh|lakhs)?',
        text
    )
    if m:
        base = int(m.group(1).replace(",", ""))
        unit = m.group(2)
        if unit == "k":
            base *= 1000
        elif unit in ("lakh", "lakhs"):
            base *= 100000
        f.max_price_per_night = float(base)

    # --- Locations ---

    # 1) Treat 'Goa' as REGION
    if "goa" in text:
        f.region = "Goa"

    # 2) Common Goa localities (extend this with what you actually have in the DB)
    known_cities = [
        "candolim",
        "baga",
        "calangute",
        "anjuna",
        "siolim",
        "assagao",
        "parra",
        "candolim",
        "nerul",
        "moira",
        "arpora",
        "saipem",
        "morjim",
        "ashvem",
        "vagator",
        "siolim",
        "colva",
        "cavelossim",
        "varca",
        "palolem",
    ]
    for city in known_cities:
        if city in text:
            f.city_or_area = city.title()  # e.g. "Candolim"
            break

    # If we detected a city but no explicit region, infer region from city where possible
    city_to_region = {
        "candolim": "Goa",
        "baga": "Goa",
        "calangute": "Goa",
        "anjuna": "Goa",
        "saipem": "Goa",
        "arpora": "Goa",
        "vagator": "Goa",
        # add whatever you need
    }
    if f.city_or_area:
        key = f.city_or_area.lower()
        if key in city_to_region and not f.region:
            f.region = city_to_region[key]

    return f



# =========================
# SQL / retrieval
# =========================

def _run_single_hybrid_search(
    filters: QueryFilters,
    query_vec: List[float],
    top_k: int = 5,
) -> List[ListingResult]:
    conn = get_connection()
    cur = conn.cursor()

    where_clauses = []
    params = {}

    # Country
    if filters.country:
        where_clauses.append(sql.SQL("country = %(country)s"))
        params["country"] = filters.country

    if filters.region:
        where_clauses.append(sql.SQL("region ILIKE %(region)s"))
        params["region"] = f"%{filters.region}%"

    if filters.city_or_area:
        where_clauses.append(sql.SQL("city_or_area ILIKE %(city)s"))
        params["city"] = f"%{filters.city_or_area}%"

    if filters.min_bedrooms is not None:
        where_clauses.append(sql.SQL("bedrooms >= %(min_bedrooms)s"))
        params["min_bedrooms"] = filters.min_bedrooms

    if filters.min_guests is not None:
        where_clauses.append(sql.SQL("max_guests >= %(min_guests)s"))
        params["min_guests"] = filters.min_guests

    if filters.pool_required:
        where_clauses.append(sql.SQL("pool = TRUE"))

    if filters.beachfront_required:
        where_clauses.append(sql.SQL("beachfront = TRUE"))

    if filters.max_price_per_night is not None:
        where_clauses.append(sql.SQL("price_from_per_night IS NOT NULL"))
        where_clauses.append(sql.SQL("price_from_per_night <= %(max_price)s"))
        params["max_price"] = filters.max_price_per_night

    where_sql = sql.SQL(" AND ").join(where_clauses) if where_clauses else sql.SQL("TRUE")

    params["query_vec"] = vector_to_str(query_vec)
    params["top_k"] = top_k

    query = sql.SQL("""
        SELECT
          id,
          title,
          region,
          city_or_area,
          max_guests,
          bedrooms,
          pool,
          price_from_per_night,
          rating,
          listing_url,
          cover_image_url,
          description_embedding <=> %(query_vec)s::vector AS distance
        FROM listings
        WHERE {where}
        ORDER BY description_embedding <=> %(query_vec)s::vector
        LIMIT %(top_k)s;
    """).format(where=where_sql)

    cur.execute(query, params)
    rows = cur.fetchall()

    results: List[ListingResult] = []
    for (
        _id,
        title,
        region,
        city,
        max_guests,
        bedrooms,
        pool,
        price_from_per_night,
        rating,
        listing_url,
        cover_image_url,
        distance,
    ) in rows:
        results.append(
            ListingResult(
                id=_id,
                title=title,
                region=region,
                city_or_area=city,
                max_guests=max_guests,
                bedrooms=bedrooms,
                pool=pool,
                price_from_per_night=price_from_per_night,
                rating=rating,
                listing_url=listing_url,
                cover_image_url=cover_image_url,
                distance=float(distance),
            )
        )

    cur.close()
    conn.close()
    return results


def run_hybrid_search(
    filters: QueryFilters,
    query_vec: List[float],
    top_k: int = 5,
) -> List[ListingResult]:
    """
    Try strict filters first.
    If 0 results:
      - drop city filter (keep region)
      - then, if still 0 and pool_required, drop pool requirement
    """
    # 1) Full filters
    results = _run_single_hybrid_search(filters, query_vec, top_k)
    if results:
        return results

    # 2) If city_or_area is set, relax city
    if filters.city_or_area:
        relaxed = QueryFilters(**vars(filters))
        relaxed.city_or_area = None
        results = _run_single_hybrid_search(relaxed, query_vec, top_k)
        if results:
            print("Relaxed city filter to find results.")
            return results

    # 3) If pool_required is set, relax pool
    if filters.pool_required:
        relaxed = QueryFilters(**vars(filters))
        relaxed.pool_required = False
        results = _run_single_hybrid_search(relaxed, query_vec, top_k)
        if results:
            print("Relaxed pool requirement to find results.")
            return results

    # 4) Nothing worked, return empty
    return []


# =========================
# Explanation helper
# =========================

def explain_match(filters: QueryFilters, listing: ListingResult) -> str:
    reasons = []

    if filters.min_bedrooms is not None and listing.bedrooms >= filters.min_bedrooms:
        reasons.append(
            f"has {listing.bedrooms} bedrooms (you asked for at least {filters.min_bedrooms})."
        )

    if filters.min_guests is not None and listing.max_guests >= filters.min_guests:
        reasons.append(
            f"can host up to {listing.max_guests} guests (you asked for {filters.min_guests})."
        )

    if filters.pool_required and listing.pool:
        reasons.append("includes a private pool.")

    if filters.max_price_per_night is not None and listing.price_from_per_night is not None:
        if listing.price_from_per_night <= filters.max_price_per_night:
            reasons.append(
                f"is within your budget (approx. {listing.price_from_per_night:.0f} per night)."
            )

    if listing.rating is not None:
        reasons.append(f"has a rating of {listing.rating:.1f} from guests.")

    if not reasons:
        return "This villa is semantically similar to what you asked for."

    return "It " + " ".join(reasons)


# =========================
# Public entrypoint
# =========================

def search_listings(user_query: str, top_k: int = 5) -> Tuple[QueryFilters, List[ListingResult]]:
    """
    Main function the chatbot / API should use:
    - parses filters
    - embeds query
    - runs hybrid search
    """
    filters = parse_filters_from_query(user_query)
    query_vec = get_query_embedding(user_query)
    results = run_hybrid_search(filters, query_vec, top_k=top_k)
    return filters, results


# =========================
# CLI test
# =========================

if __name__ == "__main__":
    # Example user query (change freely)
    user_query = "luxury 4 bedroom villa in Nashik for with pool 9 or more guests"
    print("User query:", user_query)

    filters, results = search_listings(user_query, top_k=5)

    print("\nParsed filters:")
    print(filters)

    print("\nTop matches:")
    if not results:
        print("No listings matched the filters. Try relaxing bedrooms/guests/pool/budget.")
    else:
        for r in results:
            reason = explain_match(filters, r)
            print(
                f"- [{r.id}] {r.title} | {r.city_or_area}, {r.region} | "
                f"{r.bedrooms} BR, max {r.max_guests} guests | "
                f"pool={r.pool} | price={r.price_from_per_night} | "
                f"rating={r.rating} | distance={r.distance:.4f}"
            )
            print(f"  -> {reason}")
