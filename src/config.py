"""Configuration loader and validator for config.toml and environment variables."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import tomllib
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.models import DestinationConfig

VALID_MAX_STOPS = {"ANY", "NON_STOP", "ONE_STOP", "TWO_PLUS_STOPS"}
VALID_CABIN_CLASSES = {"ECONOMY", "PREMIUM_ECONOMY", "BUSINESS", "FIRST"}
IATA_PATTERN = re.compile(r"^[A-Z]{3}$")


class ConfigError(ValueError):
    """Raised when configuration file or environment values are invalid."""


@dataclass(frozen=True)
class SearchConfig:
    origin: str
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
    bootstrap_durations: int
    request_delay_sec: float


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    fallback: list[str]


@dataclass(frozen=True)
class AnalyticsConfig:
    sd_multiplier: float
    min_samples: int
    stats_window_days: int
    min_sane_price: int
    alert_cooldown_hours: int
    re_alert_drop_pct: float
    retention_days: int


@dataclass(frozen=True)
class NotificationsConfig:
    timezone: str
    weekly_summary_enabled: bool
    weekly_summary_weekday: int
    weekly_summary_min_hour: int
    error_alert_enabled: bool
    error_alert_cooldown_hours: int


@dataclass(frozen=True)
class AppConfig:
    search: SearchConfig
    provider: ProviderConfig
    analytics: AnalyticsConfig
    notifications: NotificationsConfig
    destinations: list[DestinationConfig]
    discord_webhook_url: str
    db_path: Path
    summary_path: Path
    market_data_path: Path

    @property
    def enabled_destinations(self) -> list[DestinationConfig]:
        return [d for d in self.destinations if d.enabled]


def _validate_iata(code: str, field_name: str) -> str:
    cleaned = str(code).strip().upper()
    if not IATA_PATTERN.match(cleaned):
        raise ConfigError(f"{field_name} must be a 3-letter IATA code, got {code!r}")
    return cleaned


def load_config(config_path: str | Path = "config.toml") -> AppConfig:
    """Load, validate, and apply environment overrides to config.toml."""
    path = Path(config_path)
    if not path.is_file():
        raise ConfigError(f"Configuration file not found: {path}")

    with path.open("rb") as f:
        raw = tomllib.load(f)

    search_raw = raw.get("search", {})
    provider_raw = raw.get("provider", {})
    analytics_raw = raw.get("analytics", {})
    notif_raw = raw.get("notifications", {})
    dests_raw = raw.get("destinations", [])

    origin = _validate_iata(search_raw.get("origin", "TPE"), "search.origin")
    trip_durations = [int(d) for d in search_raw.get("trip_durations", [5, 6, 7, 8])]
    if not trip_durations or any(d < 1 or d > 365 for d in trip_durations):
        raise ConfigError(f"search.trip_durations must contain integers in 1..365, got {trip_durations!r}")

    max_stops = str(search_raw.get("max_stops", "ANY")).strip().upper()
    if max_stops not in VALID_MAX_STOPS:
        raise ConfigError(f"search.max_stops must be one of {sorted(VALID_MAX_STOPS)}, got {max_stops!r}")

    cabin_class = str(search_raw.get("cabin_class", "ECONOMY")).strip().upper()
    if cabin_class not in VALID_CABIN_CLASSES:
        raise ConfigError(f"search.cabin_class must be one of {sorted(VALID_CABIN_CLASSES)}, got {cabin_class!r}")

    adults = int(search_raw.get("adults", 1))
    if not 1 <= adults <= 9:
        raise ConfigError(f"search.adults must be between 1 and 9, got {adults}")

    min_days_ahead = int(search_raw.get("min_days_ahead", 14))
    horizon_days = int(search_raw.get("horizon_days", 300))
    sample_step_days = int(search_raw.get("sample_step_days", 7))
    durations_per_run = int(search_raw.get("durations_per_run", 1))
    bootstrap_durations = int(search_raw.get("bootstrap_durations", 2))
    request_delay_sec = float(search_raw.get("request_delay_sec", 1.0))

    if min_days_ahead < 0 or horizon_days <= min_days_ahead:
        raise ConfigError("search.horizon_days must be greater than search.min_days_ahead >= 0")
    if sample_step_days < 1:
        raise ConfigError("search.sample_step_days must be >= 1")
    if durations_per_run < 1 or bootstrap_durations < 1:
        raise ConfigError("search.durations_per_run and search.bootstrap_durations must be >= 1")
    if request_delay_sec < 0:
        raise ConfigError("search.request_delay_sec must be >= 0")

    search_cfg = SearchConfig(
        origin=origin,
        trip_durations=trip_durations,
        max_stops=max_stops,
        cabin_class=cabin_class,
        adults=adults,
        currency=str(search_raw.get("currency", "TWD")).strip().upper(),
        language=str(search_raw.get("language", "zh-TW")).strip(),
        country=str(search_raw.get("country", "TW")).strip().upper(),
        min_days_ahead=min_days_ahead,
        horizon_days=horizon_days,
        sample_step_days=sample_step_days,
        durations_per_run=durations_per_run,
        bootstrap_durations=bootstrap_durations,
        request_delay_sec=request_delay_sec,
    )

    env_provider = os.environ.get("FLIGHT_PROVIDER", "").strip().lower()
    provider_name = env_provider or str(provider_raw.get("name", "google_flights_free")).strip().lower()
    fallback = [str(p).strip().lower() for p in provider_raw.get("fallback", []) if str(p).strip()]
    provider_cfg = ProviderConfig(name=provider_name, fallback=fallback)

    sd_multiplier = float(analytics_raw.get("sd_multiplier", 2.0))
    min_samples = int(analytics_raw.get("min_samples", 15))
    stats_window_days = int(analytics_raw.get("stats_window_days", 365))
    min_sane_price = int(analytics_raw.get("min_sane_price", 1500))
    alert_cooldown_hours = int(analytics_raw.get("alert_cooldown_hours", 72))
    re_alert_drop_pct = float(analytics_raw.get("re_alert_drop_pct", 5.0))
    retention_days = int(analytics_raw.get("retention_days", 400))

    if sd_multiplier <= 0:
        raise ConfigError("analytics.sd_multiplier must be > 0")
    if min_samples < 2:
        raise ConfigError("analytics.min_samples must be >= 2")
    if stats_window_days < 1 or retention_days < 1:
        raise ConfigError("analytics.stats_window_days and retention_days must be >= 1")
    if min_sane_price < 1:
        raise ConfigError("analytics.min_sane_price must be >= 1")
    if alert_cooldown_hours < 0 or re_alert_drop_pct < 0:
        raise ConfigError("analytics.alert_cooldown_hours and re_alert_drop_pct must be >= 0")

    analytics_cfg = AnalyticsConfig(
        sd_multiplier=sd_multiplier,
        min_samples=min_samples,
        stats_window_days=stats_window_days,
        min_sane_price=min_sane_price,
        alert_cooldown_hours=alert_cooldown_hours,
        re_alert_drop_pct=re_alert_drop_pct,
        retention_days=retention_days,
    )

    tz_name = str(notif_raw.get("timezone", "Asia/Taipei")).strip()
    try:
        ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise ConfigError(f"Invalid notifications.timezone: {tz_name!r}") from exc

    weekly_weekday = int(notif_raw.get("weekly_summary_weekday", 6))
    weekly_hour = int(notif_raw.get("weekly_summary_min_hour", 18))
    if not 0 <= weekly_weekday <= 6:
        raise ConfigError("notifications.weekly_summary_weekday must be 0..6")
    if not 0 <= weekly_hour <= 23:
        raise ConfigError("notifications.weekly_summary_min_hour must be 0..23")

    notif_cfg = NotificationsConfig(
        timezone=tz_name,
        weekly_summary_enabled=bool(notif_raw.get("weekly_summary_enabled", True)),
        weekly_summary_weekday=weekly_weekday,
        weekly_summary_min_hour=weekly_hour,
        error_alert_enabled=bool(notif_raw.get("error_alert_enabled", True)),
        error_alert_cooldown_hours=int(notif_raw.get("error_alert_cooldown_hours", 24)),
    )

    destinations: list[DestinationConfig] = []
    for idx, item in enumerate(dests_raw):
        code = _validate_iata(item.get("code", ""), f"destinations[{idx}].code")
        name = str(item.get("name", code)).strip() or code
        enabled = bool(item.get("enabled", True))
        dest_origin = item.get("origin")
        parsed_origin = _validate_iata(dest_origin, f"destinations[{idx}].origin") if dest_origin else None
        dest_min_price = item.get("min_sane_price")
        parsed_min_price = int(dest_min_price) if dest_min_price is not None else None
        region = str(item.get("region", "其他")).strip() or "其他"
        destinations.append(
            DestinationConfig(
                code=code,
                name=name,
                enabled=enabled,
                origin=parsed_origin,
                min_sane_price=parsed_min_price,
                region=region,
            )
        )

    if not any(d.enabled for d in destinations):
        raise ConfigError("At least one destination in config.toml must have enabled = true")

    discord_webhook_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    db_path = Path(os.environ.get("FLIGHT_DB_PATH", "data/flight_prices.db").strip())
    summary_path = Path(os.environ.get("FLIGHT_SUMMARY_PATH", "data/latest_summary.json").strip())
    market_data_path = Path(os.environ.get("FLIGHT_MARKET_DATA_PATH", "docs/data/market.json").strip())

    return AppConfig(
        search=search_cfg,
        provider=provider_cfg,
        analytics=analytics_cfg,
        notifications=notif_cfg,
        destinations=destinations,
        discord_webhook_url=discord_webhook_url,
        db_path=db_path,
        summary_path=summary_path,
        market_data_path=market_data_path,
    )
