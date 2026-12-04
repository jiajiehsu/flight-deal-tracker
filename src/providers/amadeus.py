"""Amadeus Self-Service Flight Offers Search provider."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import logging
import os
import time
from typing import Any, Callable

from src.models import FareQuote, RouteQuery, build_google_flights_url
from src.providers.base import (
    FlightProvider,
    ProviderConfigError,
    ProviderError,
    http_get_json,
    http_post_form_json,
)
from src.sampling import generate_sample_dates, select_durations_for_run

logger = logging.getLogger(__name__)


class AmadeusProvider(FlightProvider):
    """Fetches round-trip fares via Amadeus OAuth2 + Flight Offers Search API."""

    name = "amadeus"
    supports_calendar_api = False

    def __init__(self, today_fn: Callable[[], date] | None = None) -> None:
        self._today_fn = today_fn or date.today
        self._token: str | None = None
        self._token_expires_at: float = 0.0

    @staticmethod
    def _base_url() -> str:
        env = os.environ.get("AMADEUS_ENV", "test").strip().lower()
        return "https://api.amadeus.com" if env == "production" else "https://test.api.amadeus.com"

    def _get_token(self) -> str:
        now = time.time()
        if self._token and now < self._token_expires_at - 60:
            return self._token

        client_id = os.environ.get("AMADEUS_CLIENT_ID", "").strip()
        client_secret = os.environ.get("AMADEUS_CLIENT_SECRET", "").strip()
        if not client_id or not client_secret:
            raise ProviderConfigError(
                "AMADEUS_CLIENT_ID and AMADEUS_CLIENT_SECRET are required for provider 'amadeus'"
            )

        resp = http_post_form_json(
            f"{self._base_url()}/v1/security/oauth2/token",
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            },
        )
        token = resp.get("access_token")
        if not token:
            raise ProviderError("Amadeus OAuth2 response missing access_token")
        expires_in = int(resp.get("expires_in", 1799))
        self._token = str(token)
        self._token_expires_at = now + expires_in
        return self._token

    @staticmethod
    def _max_stops_per_leg(max_stops: str) -> int | None:
        return {
            "ANY": None,
            "NON_STOP": 0,
            "ONE_STOP": 1,
            "TWO_PLUS_STOPS": 2,
        }.get(max_stops)

    @staticmethod
    def _pick_cheapest_offer(offers: list[dict[str, Any]], max_stops_per_leg: int | None) -> tuple[float, str, int | None] | None:
        best: tuple[float, str, int | None] | None = None
        for offer in offers:
            price_info = offer.get("price", {})
            raw_total = price_info.get("grandTotal") or price_info.get("total")
            if raw_total is None:
                continue
            price = float(raw_total)
            itineraries = offer.get("itineraries") or []
            leg_stops = [max(0, len(itin.get("segments") or []) - 1) for itin in itineraries]
            if max_stops_per_leg is not None and any(s > max_stops_per_leg for s in leg_stops):
                continue
            total_stops = sum(leg_stops) if leg_stops else None
            carriers = offer.get("validatingAirlineCodes") or []
            if not carriers and itineraries:
                first_segs = itineraries[0].get("segments") or []
                if first_segs:
                    carriers = [first_segs[0].get("carrierCode", "")]
            airline = ",".join(c for c in carriers if c)
            if best is None or price < best[0]:
                best = (price, airline, total_stops)
        return best

    def fetch_route_fares(self, query: RouteQuery) -> list[FareQuote]:
        token = self._get_token()
        today = self._today_fn()
        sample_dates = generate_sample_dates(
            today=today,
            min_days_ahead=query.min_days_ahead,
            horizon_days=query.horizon_days,
            sample_step_days=query.sample_step_days,
            run_slot_index=query.run_slot_index,
        )
        durations = select_durations_for_run(
            trip_durations=query.trip_durations,
            durations_per_run=query.durations_per_run,
            run_slot_index=query.run_slot_index,
        )

        cabin_map = {
            "ECONOMY": "ECONOMY",
            "PREMIUM_ECONOMY": "PREMIUM_ECONOMY",
            "BUSINESS": "BUSINESS",
            "FIRST": "FIRST",
        }
        max_stops_per_leg = self._max_stops_per_leg(query.max_stops)
        base_url = self._base_url()
        headers = {"Authorization": f"Bearer {token}"}

        pairs = [(d, dur) for dur in durations for d in sample_dates]
        quotes: list[FareQuote] = []
        failed_attempts = 0
        last_error: Exception | None = None

        for idx, (out_day, dur) in enumerate(pairs):
            ret_day = out_day + timedelta(days=dur)
            out_str = out_day.strftime("%Y-%m-%d")
            ret_str = ret_day.strftime("%Y-%m-%d")

            params: dict[str, Any] = {
                "originLocationCode": query.origin,
                "destinationLocationCode": query.destination,
                "departureDate": out_str,
                "returnDate": ret_str,
                "adults": query.adults,
                "currencyCode": query.currency,
                "travelClass": cabin_map.get(query.cabin_class, "ECONOMY"),
                "max": 5,
            }
            if query.max_stops == "NON_STOP":
                params["nonStop"] = "true"

            try:
                data = http_get_json(
                    f"{base_url}/v2/shopping/flight-offers",
                    params=params,
                    headers=headers,
                )
            except ProviderError as exc:
                failed_attempts += 1
                last_error = exc
                logger.warning("[%s] Amadeus %s failed: %s", query.route_id, out_str, exc)
            else:
                picked = self._pick_cheapest_offer(data.get("data") or [], max_stops_per_leg)
                if picked is not None:
                    price, airline, stops = picked
                    quotes.append(
                        FareQuote(
                            route_id=query.route_id,
                            origin=query.origin,
                            destination=query.destination,
                            outbound_date=out_str,
                            return_date=ret_str,
                            trip_days=dur,
                            price=price,
                            currency=query.currency,
                            provider=self.name,
                            fetched_at=datetime.now(timezone.utc).isoformat(),
                            airline=airline,
                            stops=stops,
                            booking_url=build_google_flights_url(
                                query.origin,
                                query.destination,
                                out_str,
                                ret_str,
                                currency=query.currency,
                                language=query.language,
                            ),
                        )
                    )

            if query.request_delay_sec > 0 and idx + 1 < len(pairs):
                time.sleep(min(query.request_delay_sec, 1.0))

        if pairs and failed_attempts == len(pairs):
            raise ProviderError(f"All Amadeus requests failed for {query.route_id}: {last_error}")

        return quotes
