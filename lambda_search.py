# scraper/lambda_search.py
import json
from decimal import Decimal

from scraper.semantic_search import search_listings, explain_match


def handler(event, context):
    """
    AWS Lambda handler for villa search.

    Expects API Gateway proxy event with JSON body:
      { "query": "...", "top_k": 5 }
    """

    # 1. Parse body
    body = event.get("body")
    if isinstance(body, str):
        try:
            body = json.loads(body or "{}")
        except json.JSONDecodeError:
            body = {}
    elif body is None:
        body = {}

    user_query = body.get("query", "")
    top_k = body.get("top_k", 5)

    if not user_query:
        return {
            "statusCode": 400,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"error": "query is required"}),
        }

    # 2. Run retrieval
    filters, results = search_listings(user_query, top_k=top_k)

    out_results = []
    for r in results:
        explanation = explain_match(filters, r)
        out_results.append({
            "id": r.id,
            "title": r.title,
            "region": r.region,
            "city_or_area": r.city_or_area,
            "max_guests": r.max_guests,
            "bedrooms": r.bedrooms,
            "pool": r.pool,
            "price_from_per_night": r.price_from_per_night,
            "rating": r.rating,
            "listing_url": getattr(r, "listing_url", None),
            "cover_image_url": getattr(r, "cover_image_url", None),
            "explanation": explanation,
            "distance": r.distance,
        })

    response = {
        "query": user_query,
        "filters": {
            "country": filters.country,
            "region": filters.region,
            "city_or_area": filters.city_or_area,
            "min_bedrooms": filters.min_bedrooms,
            "min_guests": filters.min_guests,
            "pool_required": filters.pool_required,
            "beachfront_required": filters.beachfront_required,
            "max_price_per_night": filters.max_price_per_night,
        },
        "results": out_results,
    }

    return {
        "statusCode": 200,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(response, default=_json_default),
    }


def _json_default(value):
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")

if __name__ == "__main__":
    # Simple local test for the Lambda handler
    test_event = {
        "body": json.dumps({
            "query": "luxury 4 bedroom villa in Candolim with private pool for 8 guests",
            "top_k": 5
        })
    }
    resp = handler(test_event, None)
    print("Status:", resp["statusCode"])
    print("Body:", resp["body"])
