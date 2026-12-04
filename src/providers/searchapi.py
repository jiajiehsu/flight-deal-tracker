"""SearchAPI.io Google Flights Calendar provider."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import logging
import os
from typing import Callable

from src.models import FareQuote, RouteQuery, build_google_flights_url
from src.providers.base import FlightProvider, ProviderConfigError, ProviderError, http_get_json
from src.sampling import generate_calendar_windows

logger = logging.getLogger(__name__)

SEARCHAPI_ENDPOINT = "https://www.searchapi.io/api/v1/search"


class SearchApiProvider(FlightProvider):
    """Fetches round-trip fare calendars from SearchAPI.io (`google_flights_calendar`)."""

    name = "searchapi"
    supports_calendar_api = True

    def __init__(self, today_fn: Callable[[], date] | None = None) -> None:
        self._today_fn = today_fn or date.today

    def fetch_route_fares(self, query: RouteQuery) -> list[FareQuote]:
        api_key = os.environ.get("SEARCHAPI_API_KEY", "").strip()
        if not api_key:
            raise ProviderConfigError(
                "SEARCHAPI_API_KEY environment variable is required for provider 'searchapi'"
            )

        stops_map = {
            "ANY": "any",
            "NON_STOP": "nonstop",
            "ONE_STOP": "one_stop_or_fewer",
            "TWO_PLUS_STOPS": "two_stops_or_fewer",
        }
        cabin_map = {
            "ECONOMY": "economy",
            "PREMIUM_ECONOMY": "premium_economy",
            "BUSINESS": "business",
            "FIRST": "first_class",
        }

        today = self._today_fn()
        # Keep each window <= 10 days so outbound*return matrix stays safely under 200 pairs.
        windows = generate_calendar_windows(
            today=today,
            min_days_ahead=query.min_days_ahead,
            horizon_days=query.horizon_days,
            window_days=10,
        )
        allowed_durations = set(query.trip_durations)
        min_dur = min(allowed_durations)
        max_dur = max(allowed_durations)
        max_horizon_date = today + timedelta(days=329)

        quotes: list[FareQuote] = []
        failed_windows = 0
        last_error: Exception | None = None

        for win_start, win_end in windows:
            ret_start = win_start + timedelta(days=min_dur)
            ret_end = min(max_horizon_date, win_end + timedelta(days=max_dur))
            if ret_start > ret_end:
                continue

            params = {
                "engine": "google_flights_calendar",
                "api_key": api_key,
                "flight_type": "round_trip",
                "departure_id": query.origin,
                "arrival_id": query.destination,
                "outbound_date": win_start.strftime("%Y-%m-%d"),
                "return_date": ret_start.strftime("%Y-%m-%d"),
                "outbound_date_start": win_start.strftime("%Y-%m-%d"),
                "outbound_date_end": win_end.strftime("%Y-%m-%d"),
                "return_date_start": ret_start.strftime("%Y-%m-%d"),
                "return_date_end": ret_end.strftime("%Y-%m-%d"),
                "currency": query.currency,
                "hl": query.language.lower(),
                "gl": query.country.lower(),
                "stops": stops_map.get(query.max_stops, "any"),
                "travel_class": cabin_map.get(query.cabin_class, "economy"),
                "adults": str(query.adults),
            }

            try:
                data = http_get_json(SEARCHAPI_ENDPOINT, params=params)
            except ProviderError as exc:
                failed_windows += 1
                last_error = exc
                logger.warning("[%s] SearchAPI window %s..%s failed: %s", query.route_id, win_start, win_end, exc)
                continue

            if data.get("error"):
                failed_windows += 1
                last_error = ProviderError(str(data["error"]))
                logger.warning("[%s] SearchAPI error for %s..%s: %s", query.route_id, win_start, win_end, data["error"])
                continue

            fetched_at = datetime.now(timezone.utc).isoformat()
            entries = data.get("calendar") or data.get("prices") or []
            for entry in entries:
                if entry.get("has_no_flights"):
                    continue
                price = entry.get("price")
                out_str = entry.get("departure") or entry.get("outbound_date")
                ret_str = entry.get("return") or entry.get("return_date")
                if price is None or not out_str or not ret_str:
                    continue
                try:
                    out_d = date.fromisoformat(str(out_str))
                    ret_d = date.fromisoformat(str(ret_str))
                except ValueError:
                    continue
                trip_days = (ret_d - out_d).days
                if trip_days not in allowed_durations:
                    continue
                quotes.append(
                    FareQuote(
                        route_id=query.route_id,
                        origin=query.origin,
                        destination=query.destination,
                        outbound_date=str(out_str),
                        return_date=str(ret_str),
                        trip_days=trip_days,
                        price=float(price),
                        currency=query.currency,
                        provider=self.name,
                        fetched_at=fetched_at,
                        booking_url=build_google_flights_url(
                            query.origin,
                            query.destination,
                            str(out_str),
                            str(ret_str),
                            currency=query.currency,
                            language=query.language,
                        ),
                    )
                )

        if windows and failed_windows == len(windows):
            raise ProviderError(f"All SearchAPI requests failed for {query.route_id}: {last_error}")

        return quotes
