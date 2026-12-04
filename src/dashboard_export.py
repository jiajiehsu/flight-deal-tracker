"""Export flight price statistics, forward curves, and alert history for the web terminal."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

from src.analytics import compute_route_stats, detect_deals
from src.config import AppConfig
from src.models import RouteQuery, RouteStats
from src.providers.mock import MockProvider
from src.storage import PriceStorage


def export_market_data(
    cfg: AppConfig,
    storage: PriceStorage,
    route_stats_list: list[RouteStats],
    provider_name: str,
    status: str,
    generated_at: datetime,
    today: date,
    output_path: Path,
    is_demo: bool = False,
) -> dict[str, Any]:
    """Build and write docs/data/market.json from SQLite state and current route stats."""
    dest_by_route = {
        f"{d.origin or cfg.search.origin}-{d.code}": d
        for d in cfg.enabled_destinations
    }

    routes_payload: list[dict[str, Any]] = []
    for s in route_stats_list:
        dest_cfg = dest_by_route.get(s.route_id)
        min_sane = (
            dest_cfg.min_sane_price
            if dest_cfg and dest_cfg.min_sane_price is not None
            else cfg.analytics.min_sane_price
        )
        raw_quotes = storage.get_latest_route_quotes(
            s.route_id, today=today, window_days=cfg.analytics.stats_window_days
        )
        valid_quotes = [q for q in raw_quotes if q.price >= min_sane]
        history = storage.get_route_daily_trend(s.route_id, today=today, window_days=180)

        week_change_pct: float | None = None
        if s.best_quote and s.week_ago_min_price and s.week_ago_min_price > 0:
            week_change_pct = round(
                (s.best_quote.price - s.week_ago_min_price) / s.week_ago_min_price * 100.0, 2
            )

        best_z_score: float | None = None
        if s.best_quote and s.sd_price > 0:
            best_z_score = round((s.best_quote.price - s.mean_price) / s.sd_price, 2)

        routes_payload.append(
            {
                "route_id": s.route_id,
                "origin": s.origin,
                "destination": s.destination,
                "name": s.destination_name,
                "region": dest_cfg.region if dest_cfg else "其他",
                "enabled": dest_cfg.enabled if dest_cfg else True,
                "stats": {
                    "sample_count": s.sample_count,
                    "mean_price": round(s.mean_price, 2),
                    "sd_price": round(s.sd_price, 2),
                    "threshold_price": round(s.threshold_price, 2),
                    "min_price": round(s.min_price, 2),
                    "max_price": round(s.max_price, 2),
                    "week_ago_min_price": round(s.week_ago_min_price, 2)
                    if s.week_ago_min_price is not None
                    else None,
                    "week_change_pct": week_change_pct,
                    "best_z_score": best_z_score,
                },
                "best_quote": asdict(s.best_quote) if s.best_quote else None,
                "quotes": [
                    {
                        "outbound_date": q.outbound_date,
                        "return_date": q.return_date,
                        "trip_days": q.trip_days,
                        "price": q.price,
                        "airline": q.airline,
                        "stops": q.stops,
                        "booking_url": q.booking_url,
                    }
                    for q in valid_quotes
                ],
                "history": history,
            }
        )

    payload: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": generated_at.isoformat(),
        "provider": provider_name,
        "status": status,
        "is_demo": is_demo,
        "config": {
            "origin": cfg.search.origin,
            "currency": cfg.search.currency,
            "trip_durations": cfg.search.trip_durations,
            "max_stops": cfg.search.max_stops,
            "sd_multiplier": cfg.analytics.sd_multiplier,
            "min_samples": cfg.analytics.min_samples,
            "repo": os.environ.get("GITHUB_REPOSITORY", ""),
        },
        "configured_routes": [
            {
                "route_id": f"{d.origin or cfg.search.origin}-{d.code}",
                "origin": d.origin or cfg.search.origin,
                "destination": d.code,
                "name": d.name,
                "region": d.region,
                "enabled": d.enabled,
                "min_sane_price": d.min_sane_price,
            }
            for d in cfg.destinations
        ],
        "health": storage.get_weekly_run_health(days=7, now=generated_at),
        "routes": routes_payload,
        "recent_alerts": storage.get_recent_alerts(limit=50),
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return payload


def generate_demo_market_data(
    cfg: AppConfig,
    output_path: Path,
    now_local: datetime | None = None,
) -> dict[str, Any]:
    """Generate a realistic multi-day synthetic snapshot so the dashboard works out-of-the-box."""
    tz = ZoneInfo(cfg.notifications.timezone)
    ref_local = now_local or datetime.now(timezone.utc).astimezone(tz)
    today = ref_local.date()

    with PriceStorage(":memory:") as storage:
        # Populate 14 historical scrape days across durations so trend charts and week_ago_min work
        for day_offset in range(13, -1, -1):
            scrape_day = today - timedelta(days=day_offset)
            env_overrides = (
                {"MOCK_INJECT_DEAL": "1", "MOCK_DEAL_DESTS": "CMB,NRT,UBN"}
                if day_offset == 0
                else {"MOCK_INJECT_DEAL": "0"}
            )
            with patch.dict(os.environ, env_overrides):
                provider = MockProvider(today_fn=lambda d=scrape_day: d)
                run_dt = datetime.combine(scrape_day, ref_local.timetz())
                day_quotes_count = 0

                for dest in cfg.enabled_destinations:
                    origin = dest.origin or cfg.search.origin
                    route_id = f"{origin}-{dest.code}"
                    durations_count = len(cfg.search.trip_durations) if day_offset == 0 else 1
                    query = RouteQuery(
                        route_id=route_id,
                        origin=origin,
                        destination=dest.code,
                        destination_name=dest.name,
                        trip_durations=cfg.search.trip_durations,
                        max_stops=cfg.search.max_stops,
                        cabin_class=cfg.search.cabin_class,
                        adults=cfg.search.adults,
                        currency=cfg.search.currency,
                        language=cfg.search.language,
                        country=cfg.search.country,
                        min_days_ahead=cfg.search.min_days_ahead,
                        horizon_days=cfg.search.horizon_days,
                        sample_step_days=cfg.search.sample_step_days,
                        durations_per_run=durations_count,
                        request_delay_sec=0.0,
                        run_slot_index=13 - day_offset,
                    )
                    quotes = provider.fetch_route_fares(query)
                    day_quotes_count += storage.save_quotes(quotes, scrape_date=scrape_day.isoformat())

                storage.record_run_log(
                    started_at=run_dt.astimezone(timezone.utc),
                    finished_at=(run_dt + timedelta(minutes=3)).astimezone(timezone.utc),
                    provider="mock",
                    quotes_saved=day_quotes_count,
                    deals_found=3 if day_offset == 0 else 0,
                    status="ok",
                )

        route_stats_list: list[RouteStats] = []
        for dest in cfg.enabled_destinations:
            origin = dest.origin or cfg.search.origin
            route_id = f"{origin}-{dest.code}"
            min_sane = dest.min_sane_price or cfg.analytics.min_sane_price
            prices = storage.get_route_price_history(
                route_id, cfg.analytics.stats_window_days, today
            )
            best_quote = storage.get_latest_best_quote(route_id, today)
            week_ago_min = storage.get_week_ago_min_price(route_id, today)
            stats = compute_route_stats(
                route_id=route_id,
                origin=origin,
                destination=dest.code,
                destination_name=dest.name,
                currency=cfg.search.currency,
                prices=prices,
                best_quote=best_quote,
                week_ago_min_price=week_ago_min,
                sd_multiplier=cfg.analytics.sd_multiplier,
                min_sane_price=min_sane,
            )
            route_stats_list.append(stats)

            latest_quotes = storage.get_latest_route_quotes(
                route_id, today=today, window_days=cfg.analytics.stats_window_days
            )
            for deal in detect_deals(
                new_quotes=latest_quotes,
                stats=stats,
                min_samples=cfg.analytics.min_samples,
                sd_multiplier=cfg.analytics.sd_multiplier,
                min_sane_price=min_sane,
            ):
                storage.record_alert_sent(
                    route_id=deal.quote.route_id,
                    outbound_date=deal.quote.outbound_date,
                    return_date=deal.quote.return_date,
                    alerted_price=deal.quote.price,
                    threshold_price=deal.stats.threshold_price,
                    mean_price=deal.stats.mean_price,
                    sd_price=deal.stats.sd_price,
                    z_score=deal.z_score,
                    sent_at=ref_local.astimezone(timezone.utc),
                )

        return export_market_data(
            cfg=cfg,
            storage=storage,
            route_stats_list=route_stats_list,
            provider_name="demo",
            status="ok",
            generated_at=ref_local,
            today=today,
            output_path=output_path,
            is_demo=True,
        )
