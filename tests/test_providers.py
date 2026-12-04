"""Tests for pluggable flight providers and automatic fallback manager."""

from __future__ import annotations

from datetime import date, datetime
import importlib.util
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.models import FareQuote, RouteQuery
from src.providers import ProviderManager
from src.providers.amadeus import AmadeusProvider
from src.providers.base import FlightProvider, ProviderConfigError, ProviderError
from src.providers.google_flights_free import GoogleFlightsFreeProvider
from src.providers.mock import MockProvider
from src.providers.searchapi import SearchApiProvider
from src.providers.serpapi import SerpApiProvider


def _fake_fli_models() -> SimpleNamespace:
    class _FakeAirport(SimpleNamespace):
        __members__ = {"TPE": "TPE", "CMB": "CMB"}

    return SimpleNamespace(
        Airport=_FakeAirport,
        MaxStops=SimpleNamespace(ANY=0, NON_STOP=1, ONE_STOP_OR_FEWER=2, TWO_OR_FEWER_STOPS=3),
        SeatType=SimpleNamespace(ECONOMY=1, PREMIUM_ECONOMY=2, BUSINESS=3, FIRST=4),
        TripType=SimpleNamespace(ROUND_TRIP=1),
        PassengerInfo=lambda **kw: SimpleNamespace(**kw),
        FlightSegment=lambda **kw: SimpleNamespace(**kw),
        DateSearchFilters=lambda **kw: SimpleNamespace(**kw),
    )


def _sample_query(dest: str = "CMB", horizon: int = 28) -> RouteQuery:
    return RouteQuery(
        route_id=f"TPE-{dest}",
        origin="TPE",
        destination=dest,
        destination_name="Test Dest",
        trip_durations=[5, 6, 7, 8],
        max_stops="ANY",
        cabin_class="ECONOMY",
        adults=1,
        currency="TWD",
        language="zh-TW",
        country="TW",
        min_days_ahead=14,
        horizon_days=horizon,
        sample_step_days=7,
        durations_per_run=1,
        request_delay_sec=0.0,
        run_slot_index=0,
    )


class TestGoogleFlightsFreeProvider(unittest.TestCase):
    def _maybe_patch_fli(self, provider: GoogleFlightsFreeProvider):
        if importlib.util.find_spec("fli") is not None:
            return patch.object(provider, "_import_fli", wraps=provider._import_fli)
        return patch.object(provider, "_import_fli", return_value=(_fake_fli_models(), SimpleNamespace()))

    def test_fetches_and_parses_dates_with_mocked_fli(self) -> None:
        calls: list[dict] = []

        class FakeSearchDates:
            def search(self, filters, currency=None, language=None, country=None):
                calls.append(
                    {
                        "from_date": filters.from_date,
                        "duration": filters.duration,
                        "currency": currency,
                    }
                )
                d1 = datetime.strptime(filters.from_date, "%Y-%m-%d")
                d2 = datetime.strptime(filters.flight_segments[1].travel_date, "%Y-%m-%d")
                return [SimpleNamespace(date=(d1, d2), price=19800.0, currency=currency)]

        provider = GoogleFlightsFreeProvider(
            today_fn=lambda: date(2026, 12, 4),
            sleep_fn=lambda _: None,
            search_dates_factory=FakeSearchDates,
        )
        with self._maybe_patch_fli(provider):
            quotes = provider.fetch_route_fares(_sample_query("CMB", horizon=28))
        self.assertEqual(len(quotes), 3)  # days +14, +21, +28
        self.assertEqual(quotes[0].price, 19800.0)
        self.assertEqual(quotes[0].currency, "TWD")
        self.assertIn("https://www.google.com/travel/flights?", quotes[0].booking_url)
        self.assertEqual(calls[0]["duration"], 5)

    def test_raises_provider_error_when_all_dates_fail(self) -> None:
        class BrokenSearchDates:
            def search(self, filters, **kwargs):
                raise RuntimeError("blocked by consent")

        provider = GoogleFlightsFreeProvider(
            today_fn=lambda: date(2026, 12, 4),
            sleep_fn=lambda _: None,
            search_dates_factory=BrokenSearchDates,
        )
        with self._maybe_patch_fli(provider):
            with self.assertRaises(ProviderError):
                provider.fetch_route_fares(_sample_query("CMB", horizon=21))

    def test_missing_fli_raises_provider_config_error(self) -> None:
        provider = GoogleFlightsFreeProvider()
        with patch.dict("sys.modules", {"fli": None, "fli.models": None, "fli.search": None}):
            with self.assertRaises(ProviderConfigError):
                provider.fetch_route_fares(_sample_query("CMB", horizon=21))


class TestHttpProviders(unittest.TestCase):
    def test_serpapi_requires_api_key(self) -> None:
        with patch.dict(os.environ, {"SERPAPI_API_KEY": ""}, clear=False):
            with self.assertRaises(ProviderConfigError):
                SerpApiProvider().fetch_route_fares(_sample_query())

    def test_serpapi_parses_calendar_prices(self) -> None:
        fake_response = {
            "prices": [
                {"outbound_date": "2027-01-10", "return_date": "2027-01-15", "price": 20500},
                {"outbound_date": "2027-01-11", "return_date": "2027-01-16", "price": 21200},
            ]
        }
        with patch.dict(os.environ, {"SERPAPI_API_KEY": "test-key"}):
            with patch("src.providers.serpapi.http_get_json", return_value=fake_response) as mock_get:
                provider = SerpApiProvider(today_fn=lambda: date(2026, 12, 4))
                quotes = provider.fetch_route_fares(_sample_query(horizon=60))
        self.assertEqual(mock_get.call_count, 1)
        self.assertEqual(len(quotes), 2)
        self.assertEqual(quotes[0].provider, "serpapi")
        self.assertEqual(quotes[0].trip_days, 5)

    def test_searchapi_filters_durations_and_no_flights(self) -> None:
        fake_response = {
            "calendar": [
                {"departure": "2027-01-10", "return": "2027-01-15", "price": 19900},  # 5d -> keep
                {"departure": "2027-01-10", "return": "2027-01-19", "price": 18000},  # 9d -> skip
                {"departure": "2027-01-11", "return": "2027-01-17", "has_no_flights": True},
            ]
        }
        with patch.dict(os.environ, {"SEARCHAPI_API_KEY": "test-key"}):
            with patch("src.providers.searchapi.http_get_json", return_value=fake_response):
                provider = SearchApiProvider(today_fn=lambda: date(2026, 12, 4))
                quotes = provider.fetch_route_fares(_sample_query(horizon=23))
        self.assertEqual(len(quotes), 1)
        self.assertEqual(quotes[0].price, 19900.0)
        self.assertEqual(quotes[0].trip_days, 5)

    def test_amadeus_oauth_and_offer_parsing(self) -> None:
        fake_token = {"access_token": "tok-123", "expires_in": 1800}
        fake_offers = {
            "data": [
                {
                    "price": {"grandTotal": "24500.00"},
                    "validatingAirlineCodes": ["SQ"],
                    "itineraries": [
                        {"segments": [{"carrierCode": "SQ"}, {"carrierCode": "SQ"}]},
                        {"segments": [{"carrierCode": "SQ"}, {"carrierCode": "SQ"}]},
                    ],
                },
                {
                    "price": {"grandTotal": "22100.00"},
                    "validatingAirlineCodes": ["CX"],
                    "itineraries": [
                        {"segments": [{"carrierCode": "CX"}, {"carrierCode": "CX"}]},
                        {"segments": [{"carrierCode": "CX"}]},
                    ],
                },
            ]
        }
        with patch.dict(
            os.environ,
            {"AMADEUS_CLIENT_ID": "cid", "AMADEUS_CLIENT_SECRET": "sec", "AMADEUS_ENV": "test"},
        ):
            with patch("src.providers.amadeus.http_post_form_json", return_value=fake_token) as mock_post:
                with patch("src.providers.amadeus.http_get_json", return_value=fake_offers):
                    provider = AmadeusProvider(today_fn=lambda: date(2026, 12, 4))
                    quotes = provider.fetch_route_fares(_sample_query(horizon=21))
        self.assertEqual(mock_post.call_count, 1)  # Token fetched once and cached
        self.assertEqual(len(quotes), 2)
        self.assertEqual(quotes[0].price, 22100.0)
        self.assertEqual(quotes[0].airline, "CX")
        self.assertEqual(quotes[0].stops, 1)


class TestMockAndFallback(unittest.TestCase):
    def test_mock_provider_deterministic_and_injects_deal(self) -> None:
        with patch.dict(os.environ, {"MOCK_INJECT_DEAL": "1"}):
            p = MockProvider(today_fn=lambda: date(2026, 12, 4))
            quotes = p.fetch_route_fares(_sample_query("CMB", horizon=200))
        self.assertGreater(len(quotes), 20)
        self.assertLess(min(q.price for q in quotes), 13000.0)

    def test_provider_manager_falls_back_on_error(self) -> None:
        class FailingProvider(FlightProvider):
            name = "broken"

            def fetch_route_fares(self, query: RouteQuery) -> list[FareQuote]:
                raise ProviderError("rate limited")

        class BackupProvider(FlightProvider):
            name = "backup"

            def fetch_route_fares(self, query: RouteQuery) -> list[FareQuote]:
                return [
                    FareQuote(
                        route_id=query.route_id,
                        origin=query.origin,
                        destination=query.destination,
                        outbound_date="2027-02-01",
                        return_date="2027-02-06",
                        trip_days=5,
                        price=18000.0,
                        currency="TWD",
                        provider="backup",
                        fetched_at="2026-12-04T00:00:00+00:00",
                    )
                ]

        registry = {"broken": FailingProvider, "backup": BackupProvider}
        mgr = ProviderManager("broken", ["backup"], provider_factory=lambda n: registry[n]())
        quotes, used = mgr.fetch_route_fares(_sample_query())
        self.assertEqual(used, "backup")
        self.assertEqual(len(quotes), 1)


if __name__ == "__main__":
    unittest.main()
