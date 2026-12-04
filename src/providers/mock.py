"""Deterministic offline mock provider for local testing and CI verification."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import math
import os
import random
from typing import Callable

from src.models import FareQuote, RouteQuery, build_google_flights_url
from src.providers.base import FlightProvider
from src.sampling import generate_sample_dates, select_durations_for_run

_BASE_FARES_TWD = {
    "CMB": 21500.0,
    "ALA": 31000.0,
    "TAS": 42000.0,
    "TGD": 34000.0,
    "UBN": 26000.0,
    "NRT": 12500.0,
    "KIX": 11800.0,
    "ICN": 9200.0,
    "BKK": 8900.0,
    "LHR": 28500.0,
    "CDG": 29500.0,
    "SIN": 9800.0,
    "SYD": 24500.0,
    "SFO": 27500.0,
}


class MockProvider(FlightProvider):
    """Generates deterministic seasonal round-trip prices with optional injected deal."""

    name = "mock"
    supports_calendar_api = True

    def __init__(self, today_fn: Callable[[], date] | None = None) -> None:
        self._today_fn = today_fn or date.today

    def fetch_route_fares(self, query: RouteQuery) -> list[FareQuote]:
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
            durations_per_run=max(query.durations_per_run, 2),
            run_slot_index=query.run_slot_index,
        )

        seed_int = int(hashlib.sha256(query.route_id.encode("utf-8")).hexdigest()[:8], 16)
        rng = random.Random(seed_int + query.run_slot_index)
        base_fare = _BASE_FARES_TWD.get(query.destination, 25000.0)
        inject_deal = os.environ.get("MOCK_INJECT_DEAL", "1").strip() != "0"
        deal_dests = {
            c.strip().upper()
            for c in os.environ.get("MOCK_DEAL_DESTS", "CMB").split(",")
            if c.strip()
        }

        quotes: list[FareQuote] = []
        fetched_at = datetime.now(timezone.utc).isoformat()
        total_pairs = [(d, dur) for dur in durations for d in sample_dates]

        # Inject one clear <-2.4 SD anomaly on configured deal destinations
        deal_index = len(total_pairs) // 2 if (inject_deal and query.destination in deal_dests and total_pairs) else -1

        for idx, (out_day, dur) in enumerate(total_pairs):
            ret_day = out_day + timedelta(days=dur)
            out_str = out_day.strftime("%Y-%m-%d")
            ret_str = ret_day.strftime("%Y-%m-%d")

            seasonal_wave = math.sin((out_day.timetuple().tm_yday / 365.0) * 2 * math.pi) * (base_fare * 0.005)
            noise = rng.uniform(-base_fare * 0.06, base_fare * 0.06)
            price = round(max(3000.0, base_fare + seasonal_wave + noise))

            if idx == deal_index:
                # ~3.5 SD below seasonal baseline to reliably trigger < mean - 2*SD
                price = round(base_fare * 0.52)

            quotes.append(
                FareQuote(
                    route_id=query.route_id,
                    origin=query.origin,
                    destination=query.destination,
                    outbound_date=out_str,
                    return_date=ret_str,
                    trip_days=dur,
                    price=float(price),
                    currency=query.currency,
                    provider=self.name,
                    fetched_at=fetched_at,
                    airline="CX" if query.destination in {"CMB", "ALA"} else "KE",
                    stops=1,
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

        return quotes
