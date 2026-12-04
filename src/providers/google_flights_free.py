"""Free Google Flights provider backed by the fli (flights) library."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import logging
import time
from typing import Any, Callable

from src.models import FareQuote, RouteQuery, build_google_flights_url
from src.providers.base import FlightProvider, ProviderConfigError, ProviderError
from src.sampling import generate_sample_dates, select_durations_for_run

logger = logging.getLogger(__name__)


def _lookup_airport(airport_enum: Any, code: str) -> Any:
    member = airport_enum.__members__.get(code) or airport_enum.__members__.get(f"_{code}")
    if member is None:
        raise ProviderError(f"Airport code {code!r} is not supported by fli Airport enum")
    return member


class GoogleFlightsFreeProvider(FlightProvider):
    """Fetches round-trip prices directly from Google Flights via `flights` (fli)."""

    name = "google_flights_free"
    supports_calendar_api = False

    def __init__(
        self,
        today_fn: Callable[[], date] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        search_dates_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._today_fn = today_fn or date.today
        self._sleep_fn = sleep_fn or time.sleep
        self._search_dates_factory = search_dates_factory

    @staticmethod
    def _import_fli() -> tuple[Any, Any]:
        try:
            import fli.models as fli_models
            import fli.search as fli_search
        except ImportError as exc:
            raise ProviderConfigError(
                "Missing dependency 'flights'. Run: pip install -r requirements.txt"
            ) from exc
        return fli_models, fli_search

    def fetch_route_fares(self, query: RouteQuery) -> list[FareQuote]:
        fli_models, fli_search = self._import_fli()

        origin_airport = _lookup_airport(fli_models.Airport, query.origin)
        dest_airport = _lookup_airport(fli_models.Airport, query.destination)

        stops_map = {
            "ANY": fli_models.MaxStops.ANY,
            "NON_STOP": fli_models.MaxStops.NON_STOP,
            "ONE_STOP": fli_models.MaxStops.ONE_STOP_OR_FEWER,
            "TWO_PLUS_STOPS": fli_models.MaxStops.TWO_OR_FEWER_STOPS,
        }
        cabin_map = {
            "ECONOMY": fli_models.SeatType.ECONOMY,
            "PREMIUM_ECONOMY": fli_models.SeatType.PREMIUM_ECONOMY,
            "BUSINESS": fli_models.SeatType.BUSINESS,
            "FIRST": fli_models.SeatType.FIRST,
        }

        max_stops = stops_map.get(query.max_stops, fli_models.MaxStops.ANY)
        seat_type = cabin_map.get(query.cabin_class, fli_models.SeatType.ECONOMY)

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

        search_client = (
            self._search_dates_factory()
            if self._search_dates_factory is not None
            else fli_search.SearchDates()
        )

        pairs = [(d, dur) for dur in durations for d in sample_dates]
        quotes: list[FareQuote] = []
        failed_attempts = 0
        last_error: Exception | None = None

        for idx, (outbound_day, dur) in enumerate(pairs):
            return_day = outbound_day + timedelta(days=dur)
            out_str = outbound_day.strftime("%Y-%m-%d")
            ret_str = return_day.strftime("%Y-%m-%d")

            try:
                filters = fli_models.DateSearchFilters(
                    trip_type=fli_models.TripType.ROUND_TRIP,
                    passenger_info=fli_models.PassengerInfo(adults=query.adults),
                    flight_segments=[
                        fli_models.FlightSegment(
                            departure_airport=[[origin_airport, 0]],
                            arrival_airport=[[dest_airport, 0]],
                            travel_date=out_str,
                        ),
                        fli_models.FlightSegment(
                            departure_airport=[[dest_airport, 0]],
                            arrival_airport=[[origin_airport, 0]],
                            travel_date=ret_str,
                        ),
                    ],
                    stops=max_stops,
                    seat_type=seat_type,
                    from_date=out_str,
                    to_date=out_str,
                    duration=dur,
                )
                results = search_client.search(
                    filters,
                    currency=query.currency,
                    language=query.language,
                    country=query.country,
                )
            except Exception as exc:
                failed_attempts += 1
                last_error = exc
                logger.warning(
                    "[%s] %s (%s -> %s) failed: %s",
                    query.route_id,
                    out_str,
                    out_str,
                    ret_str,
                    exc,
                )
            else:
                if results:
                    fetched_at = datetime.now(timezone.utc).isoformat()
                    for dp in results:
                        price = float(dp.price)
                        if price <= 0:
                            continue
                        dp_out = dp.date[0].strftime("%Y-%m-%d")
                        dp_ret = (
                            dp.date[1].strftime("%Y-%m-%d")
                            if len(dp.date) > 1
                            else ret_str
                        )
                        quotes.append(
                            FareQuote(
                                route_id=query.route_id,
                                origin=query.origin,
                                destination=query.destination,
                                outbound_date=dp_out,
                                return_date=dp_ret,
                                trip_days=dur,
                                price=price,
                                currency=(dp.currency or query.currency).upper(),
                                provider=self.name,
                                fetched_at=fetched_at,
                                booking_url=build_google_flights_url(
                                    query.origin,
                                    query.destination,
                                    dp_out,
                                    dp_ret,
                                    currency=query.currency,
                                    language=query.language,
                                ),
                            )
                        )

            if query.request_delay_sec > 0 and idx + 1 < len(pairs):
                self._sleep_fn(query.request_delay_sec)

        if pairs and failed_attempts == len(pairs):
            raise ProviderError(
                f"All {len(pairs)} Google Flights queries failed for {query.route_id}: {last_error}"
            )

        return quotes
