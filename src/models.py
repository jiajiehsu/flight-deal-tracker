"""Core data models and URL builders for the flight deal tracker."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode


@dataclass(frozen=True)
class DestinationConfig:
    code: str
    name: str
    enabled: bool = True
    origin: str | None = None
    min_sane_price: int | None = None
    region: str = "其他"


@dataclass(frozen=True)
class RouteQuery:
    route_id: str
    origin: str
    destination: str
    destination_name: str
    trip_durations: list[int]
    max_stops: str
    cabin_class: str
    adults: int
    currency: str
    language: str
    country: str
    min_days_ahead: int
    horizon_days: int
    sample_step_days: int
    durations_per_run: int
    request_delay_sec: float
    run_slot_index: int


@dataclass(frozen=True)
class FareQuote:
    route_id: str
    origin: str
    destination: str
    outbound_date: str
    return_date: str
    trip_days: int
    price: float
    currency: str
    provider: str
    fetched_at: str
    airline: str = ""
    stops: int | None = None
    booking_url: str = ""


@dataclass(frozen=True)
class RouteStats:
    route_id: str
    origin: str
    destination: str
    destination_name: str
    currency: str
    sample_count: int
    mean_price: float
    sd_price: float
    threshold_price: float
    min_price: float
    max_price: float
    best_quote: FareQuote | None
    week_ago_min_price: float | None


@dataclass(frozen=True)
class DealAlert:
    quote: FareQuote
    stats: RouteStats
    z_score: float
    discount_amount: float
    discount_pct: float
    is_price_drop_update: bool = False


def build_google_flights_url(
    origin: str,
    destination: str,
    outbound_date: str,
    return_date: str,
    currency: str = "TWD",
    language: str = "zh-TW",
) -> str:
    """Build a direct Google Flights search link for a round-trip itinerary."""
    query = f"Flights from {origin} to {destination} on {outbound_date} through {return_date}"
    params = {
        "q": query,
        "curr": currency,
        "hl": language,
    }
    return f"https://www.google.com/travel/flights?{urlencode(params)}"
