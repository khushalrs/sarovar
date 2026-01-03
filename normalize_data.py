import html
import json
import re
from typing import Any, Dict, Iterable, List, Optional, Set

from bs4 import BeautifulSoup  # pip install beautifulsoup4

SOURCE_PATH = "scraper/stayvista_properties_enhanced.json"
OUTPUT_PATH = "scraper/clean_listings.json"


def html_to_text(value: Optional[str]) -> str:
    """Convert HTML-encoded strings into normalized plain text."""
    if not value:
        return ""

    soup = BeautifulSoup(value, "html.parser")
    text = soup.get_text(separator="\n")
    text = html.unescape(text).replace("\xa0", " ")

    cleaned_lines: List[str] = []
    for line in text.splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if line:
            cleaned_lines.append(line)

    return "\n".join(cleaned_lines).strip()


def clean_amenities(raw_amenities: Optional[Iterable[str]]) -> List[str]:
    """Strip pricing info and deduplicate amenity names."""
    if not raw_amenities:
        return []

    cleaned: List[str] = []
    seen: Set[str] = set()

    for amenity in raw_amenities:
        if not amenity:
            continue

        amenity = html.unescape(amenity)
        amenity = amenity.split("(")[0]
        amenity = re.sub(r"\s+", " ", amenity).strip(" -•\t")

        if not amenity:
            continue

        key = amenity.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(amenity)

    return cleaned


def parse_tags(raw_tags: Optional[Iterable[str]]) -> Dict[str, Optional[Any]]:
    """Extract rating / review counts from marketing tags."""
    rating: Optional[float] = None
    review_count: Optional[int] = None
    tag_labels: List[str] = []

    if raw_tags:
        for tag in raw_tags:
            if not tag:
                continue

            text = html.unescape(tag).strip()
            if not text:
                continue

            rating_match = re.search(r"rating[\s:-]*(\d+(?:\.\d+)?)", text, re.IGNORECASE)
            if rating_match:
                rating = float(rating_match.group(1))
                continue

            reviews_match = re.search(r"(\d+)\s*[-\s]*(?:reviews?|ratings?)", text, re.IGNORECASE)
            if reviews_match:
                review_count = int(reviews_match.group(1))
                continue

            tag_labels.append(text)

    return {
        "rating": rating,
        "review_count": review_count,
        "tag_labels": tag_labels,
    }


def normalize_price(value: Any) -> Optional[float]:
    """Convert currency strings (₹1,00,000) into a float."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        digits = re.sub(r"[^\d.]", "", value)
        if not digits:
            return None
        try:
            return float(digits)
        except ValueError:
            return None
    return None


def clean_image_urls(urls: Optional[Iterable[str]]) -> List[str]:
    """Remove duplicates and empty values from image lists."""
    if not urls:
        return []

    seen: Set[str] = set()
    deduped: List[str] = []
    for url in urls:
        if not url:
            continue
        if url not in seen:
            seen.add(url)
            deduped.append(url)
    return deduped


def combine_text_fields(cleaned_listing: Dict[str, Any]) -> str:
    """Aggregate textual fields for downstream inference."""
    parts: List[str] = [
        cleaned_listing.get("title") or "",
        cleaned_listing.get("short_description") or "",
        cleaned_listing.get("full_description_text") or "",
        " ".join(cleaned_listing.get("amenities_clean") or []),
    ]
    return " ".join(part for part in parts if part).strip()


def infer_numeric_from_text(text: str, keywords: Iterable[str]) -> Optional[int]:
    """Find the first integer associated with supplied keywords."""
    if not text:
        return None

    for keyword in keywords:
        escaped = re.escape(keyword)
        pattern1 = re.compile(rf"(?P<num>\d+)\s*[-\s]*{escaped}", re.IGNORECASE)
        pattern2 = re.compile(rf"{escaped}\s*(?:for|up to|upto|:)?\s*(?P<num>\d+)", re.IGNORECASE)
        for pattern in (pattern1, pattern2):
            match = pattern.search(text)
            if match:
                try:
                    return int(match.group("num"))
                except (TypeError, ValueError):
                    continue
    return None


def infer_pool_flag(text: str, amenities: Iterable[str]) -> Optional[bool]:
    """Infer pool presence from text + amenity hints."""
    haystack = " ".join([text.lower(), " ".join(a.lower() for a in amenities)])
    pool_indicators = [
        "pool",
        "swimming",
        "swim",
        "lap pool",
        "private pool",
        "infinity pool",
        "plunge pool",
    ]
    if any(indicator in haystack for indicator in pool_indicators):
        return True
    return None


def clean_listing(listing: Dict[str, Any]) -> Dict[str, Any]:
    """Apply normalization helpers & derive missing values for a listing."""
    cleaned_listing = dict(listing)

    cleaned_listing["short_description"] = html_to_text(cleaned_listing.get("short_description"))
    cleaned_listing["full_description_text"] = html_to_text(cleaned_listing.get("full_description_html"))
    cleaned_listing["amenities_clean"] = clean_amenities(cleaned_listing.get("amenities"))
    cleaned_listing["image_gallery_urls"] = clean_image_urls(cleaned_listing.get("image_gallery_urls"))

    tag_info = parse_tags(cleaned_listing.get("tags"))
    cleaned_listing.update(tag_info)

    cleaned_listing["price_from_per_night"] = normalize_price(cleaned_listing.get("price_from_per_night"))

    if not cleaned_listing.get("cover_image_url") and cleaned_listing["image_gallery_urls"]:
        cleaned_listing["cover_image_url"] = cleaned_listing["image_gallery_urls"][0]

    # Derived fallbacks pulled from descriptive text
    text_blob = combine_text_fields(cleaned_listing)

    derived_fields = [
        ("max_guests", ["guest", "guests", "people"]),
        ("bedrooms", ["bedroom", "bedrooms", "bhk"]),
        ("bathrooms", ["bathroom", "bathrooms", "bath"]),
    ]
    for field, keywords in derived_fields:
        if not cleaned_listing.get(field):
            inferred = infer_numeric_from_text(text_blob, keywords)
            if inferred:
                cleaned_listing[field] = inferred

    if cleaned_listing.get("pool") is None:
        inferred_pool = infer_pool_flag(text_blob, cleaned_listing.get("amenities_clean") or [])
        if inferred_pool is not None:
            cleaned_listing["pool"] = inferred_pool

    # Drop redundant raw collections now that clean variants exist
    cleaned_listing.pop("amenities", None)
    cleaned_listing.pop("tags", None)
    cleaned_listing.pop("full_description_html", None)

    return cleaned_listing


def main() -> None:
    with open(SOURCE_PATH) as source_file:
        raw_listings = json.load(source_file)

    cleaned = [clean_listing(listing) for listing in raw_listings]

    with open(OUTPUT_PATH, "w") as output_file:
        json.dump(cleaned, output_file, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
