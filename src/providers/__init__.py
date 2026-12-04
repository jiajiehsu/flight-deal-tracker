"""Provider registry and fallback manager for switching flight data sources."""

from __future__ import annotations

import logging
from typing import Callable

from src.models import FareQuote, RouteQuery
from src.providers.amadeus import AmadeusProvider
from src.providers.base import FlightProvider, ProviderError
from src.providers.google_flights_free import GoogleFlightsFreeProvider
from src.providers.mock import MockProvider
from src.providers.searchapi import SearchApiProvider
from src.providers.serpapi import SerpApiProvider

logger = logging.getLogger(__name__)

PROVIDERS: dict[str, Callable[[], FlightProvider]] = {
    "google_flights_free": GoogleFlightsFreeProvider,
    "serpapi": SerpApiProvider,
    "searchapi": SearchApiProvider,
    "amadeus": AmadeusProvider,
    "mock": MockProvider,
}


def create_provider(name: str) -> FlightProvider:
    key = name.strip().lower()
    factory = PROVIDERS.get(key)
    if factory is None:
        supported = ", ".join(sorted(PROVIDERS.keys()))
        raise ValueError(f"Unknown provider {name!r}. Supported providers: {supported}")
    return factory()


class ProviderManager:
    """Attempts primary provider per route and automatically falls back on ProviderError."""

    def __init__(
        self,
        primary_name: str,
        fallback_names: list[str] | None = None,
        provider_factory: Callable[[str], FlightProvider] = create_provider,
    ) -> None:
        chain_names: list[str] = []
        for candidate in [primary_name, *(fallback_names or [])]:
            cleaned = candidate.strip().lower()
            if cleaned and cleaned not in chain_names:
                chain_names.append(cleaned)
        self.chain_names = chain_names
        self._provider_factory = provider_factory
        self._instances: dict[str, FlightProvider] = {}

    def _get_provider(self, name: str) -> FlightProvider:
        if name not in self._instances:
            self._instances[name] = self._provider_factory(name)
        return self._instances[name]

    def fetch_route_fares(self, query: RouteQuery) -> tuple[list[FareQuote], str]:
        errors: list[str] = []
        for idx, pname in enumerate(self.chain_names):
            try:
                provider = self._get_provider(pname)
                quotes = provider.fetch_route_fares(query)
                if idx > 0:
                    logger.info("[%s] Fallback provider %r succeeded with %d quotes", query.route_id, pname, len(quotes))
                return quotes, pname
            except ProviderError as exc:
                errors.append(f"{pname}: {exc}")
                logger.warning("[%s] Provider %r failed: %s", query.route_id, pname, exc)

        raise ProviderError(" ; ".join(errors) if errors else "No providers configured")
