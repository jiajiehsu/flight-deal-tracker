"""SerpApi Google Flights Calendar provider."""

from __future__ import annotations

from datetime import date, datetime, timezone
import logging
import os
from typing import Callable

from src.models import FareQuote, RouteQuery, build_google_flights_url
from src.providers.base import FlightProvider, ProviderConfigError, ProviderError, http_get_json
from src.sampling import generate_calendar_windows, select_durations_for_run

logger = logging.getLogger(__name__)

SERPAPI_ENDPOINT = "https://serpapi.com/search.json"


class SerpApiProvider(FlightProvider):
    """Fetches round-trip fare calendars from SerpApi (`google_flights_calendar`)."""

    name = "serpapi"
    supports_calendar_api = True

    def __init__(self, today_fn: Callable[[], date] | None = None) -> None:
        self._today_fn = today_fn or date.today

    def fetch_route_fares(self, query: RouteQuery) -> list[FareQuote]:
        api_key = os.environ.get("SERPAPI_API_KEY", "").strip()
        if not api_key:
            raise ProviderConfigError("SERPAPI_API_KEY environment variable is required for provider 'serpapi'")

        stops_map = {
            "ANY": "0",
            "NON_STOP": "1",
            "ONE_STOP": "2",
            "TWO_PLUS_STOPS": "3",
        }
        cabin_map = {
            "ECONOMY": "1",
            "PREMIUM_ECONOMY": "2",
            "BUSINESS": "3",
            "FIRST": "4",
        }

        today = self._today_fn()
        windows = generate_calendar_windows(
            today=today,
            min_days_ahead=query.min_days_ahead,
            horizon_days=query.horizon_days,
            window_days=60,
        )
        durations = select_durations_for_run(
            trip_durations=query.trip_durations,
            durations_per_run=query.durations_per_run,
            run_slot_index=query.run_slot_index,
        )

        quotes: list[FareQuote] = []
        failed_windows = 0
        total_calls = len(durations) * len(windows)
        last_error: Exception | None = None

        for dur in durations:
            for win_start, win_end in windows:
                params = {
                    "engine": "google_flights_calendar",
                    "api_key": api_key,
                    "type": "1",
                    "departure_id": query.origin,
                    "arrival_id": query.destination,
                    "date_range_start": win_start.strftime("%Y-%m-%d"),
                    "date_range_end": win_end.strftime("%Y-%m-%d"),
                    "round_trip_days": str(dur),
                    "currency": query.currency,
                    "hl": query.language.lower(),
                    "gl": query.country.lower(),
                    "stops": stops_map.get(query.max_stops, "0"),
                    "travel_class": cabin_map.get(query.cabin_class, "1"),
                    "adults": str(query.adults),
                }
                try:
                    data = http_get_json(SERPAPI_ENDPOINT, params=params)
                except ProviderError as exc:
                    failed_windows += 1
                    last_error = exc
                    logger.warning("[%s] SerpApi window %s..%s failed: %s", query.route_id, win_start, win_end, exc)
                    continue

                err_msg = data.get("error")
                if err_msg:
                    if "hasn't returned any results" in str(err_msg) or "no results" in str(err_msg).lower():
                        logger.info("[%s] SerpApi returned no prices for %s..%s (%dd)", query.route_id, win_start, win_end, dur)
                        continue
                    failed_windows += 1
                    last_error = ProviderError(f"SerpApi error: {err_msg}")
                    logger.warning("[%s] SerpApi error for %s..%s: %s", query.route_id, win_start, win_end, err_msg)
                    continue

                fetched_at = datetime.now(timezone.utc).isoformat()
                for item in data.get("prices", []):
                    price = item.get("price")
                    out_date = item.get("outbound_date")
                    ret_date = item.get("return_date")
                    if price is None or not out_date or not ret_date:
                        continue
                    quotes.append(
                        FareQuote(
                            route_id=query.route_id,
                            origin=query.origin,
                            destination=query.destination,
                            outbound_date=str(out_date),
                            return_date=str(ret_date),
                            trip_days=dur,
                            price=float(price),
                            currency=query.currency,
                            provider=self.name,
                            fetched_at=fetched_at,
                            booking_url=build_google_flights_url(
                                query.origin,
                                query.destination,
                                str(out_date),
                                str(ret_date),
                                currency=query.currency,
                                language=query.language,
                            ),
                        )
                    )

        if total_calls > 0 and failed_windows == total_calls:
            raise ProviderError(f"All SerpApi requests failed for {query.route_id}: {last_error}")

        return quotes
