# api.py
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List

from .semantic_search import search_listings, explain_match, QueryFilters, ListingResult

app = FastAPI()

# Dev CORS – later lock this down to your domain
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class SearchRequest(BaseModel):
    query: str
    top_k: int = 5

class ListingResponse(BaseModel):
    id: int
    title: str
    region: str
    city_or_area: str
    max_guests: int
    bedrooms: int
    pool: bool | None = None
    price_from_per_night: float | None = None
    rating: float | None = None
    listing_url: str | None = None
    cover_image_url: str | None = None
    explanation: str
    distance: float

class SearchResponse(BaseModel):
    query: str
    filters: dict
    results: List[ListingResponse]


@app.post("/search", response_model=SearchResponse)
def search(req: SearchRequest):
    filters, results = search_listings(req.query, top_k=req.top_k)

    # Build explanations
    listings_out: List[ListingResponse] = []
    for r in results:
        explanation = explain_match(filters, r)
        listings_out.append(
            ListingResponse(
                id=r.id,
                title=r.title,
                region=r.region,
                city_or_area=r.city_or_area,
                max_guests=r.max_guests,
                bedrooms=r.bedrooms,
                pool=r.pool,
                price_from_per_night=r.price_from_per_night,
                rating=r.rating,
                listing_url=getattr(r, "listing_url", None),
                cover_image_url=getattr(r, "cover_image_url", None),
                explanation=explanation,
                distance=r.distance,
            )
        )

    return SearchResponse(
        query=req.query,
        filters={
            "country": filters.country,
            "region": filters.region,
            "city_or_area": filters.city_or_area,
            "min_bedrooms": filters.min_bedrooms,
            "min_guests": filters.min_guests,
            "pool_required": filters.pool_required,
            "beachfront_required": filters.beachfront_required,
            "max_price_per_night": filters.max_price_per_night,
        },
        results=listings_out,
    )
