"""CLI entry point for the GitHub Actions flight deal tracker."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
import sys
from typing import Any
from zoneinfo import ZoneInfo

from src.analytics import compute_route_stats, detect_deals
from src.config import AppConfig, load_config
from src.dashboard_export import export_market_data, generate_demo_market_data
from src.site_builder import build_site
from src.models import DealAlert, RouteQuery, RouteStats
from src.notifier.discord import DiscordNotifier, NotificationError
from src.providers import ProviderManager
from src.providers.base import ProviderError
from src.storage import PriceStorage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("flight_tracker")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Automated flight deal tracker with -2 SD alerts.")
    parser.add_argument("--config", default="config.toml", help="Path to config.toml")
    parser.add_argument("--provider", default=None, help="Override flight provider name")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run fetch and analytics without sending Discord notifications",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Do not write to SQLite DB or latest_summary.json (uses in-memory DB)",
    )
    parser.add_argument(
        "--weekly-summary",
        action="store_true",
        help="Force sending the weekly summary notification now",
    )
    parser.add_argument(
        "--test-discord",
        action="store_true",
        help="Send a Discord Webhook connectivity test message and exit",
    )
    parser.add_argument(
        "--export-demo-dashboard",
        action="store_true",
        help="Generate synthetic demo market.json for the web terminal and exit",
    )
    parser.add_argument(
        "--build-site",
        action="store_true",
        help="Build the public static flight deal website from market.json and exit",
    )
    return parser.parse_args(argv)


def _write_latest_summary(
    summary_path: Path,
    generated_at: datetime,
    provider_name: str,
    status: str,
    route_stats_list: list[RouteStats],
    deals_sent: list[DealAlert],
    errors: dict[str, str],
) -> None:
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": generated_at.isoformat(),
        "provider": provider_name,
        "status": status,
        "routes": [
            {
                "route_id": s.route_id,
                "origin": s.origin,
                "destination": s.destination,
                "destination_name": s.destination_name,
                "currency": s.currency,
                "sample_count": s.sample_count,
                "mean_price": round(s.mean_price, 2),
                "sd_price": round(s.sd_price, 2),
                "threshold_price": round(s.threshold_price, 2),
                "min_price": round(s.min_price, 2),
                "max_price": round(s.max_price, 2),
                "week_ago_min_price": s.week_ago_min_price,
                "best_quote": asdict(s.best_quote) if s.best_quote else None,
            }
            for s in route_stats_list
        ],
        "deals_triggered": [
            {
                "route_id": d.quote.route_id,
                "outbound_date": d.quote.outbound_date,
                "return_date": d.quote.return_date,
                "trip_days": d.quote.trip_days,
                "price": d.quote.price,
                "mean_price": round(d.stats.mean_price, 2),
                "threshold_price": round(d.stats.threshold_price, 2),
                "z_score": round(d.z_score, 2),
                "booking_url": d.quote.booking_url,
            }
            for d in deals_sent
        ],
        "route_errors": errors,
    }
    summary_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _should_send_weekly_summary(
    cfg: AppConfig,
    storage: PriceStorage,
    now_local: datetime,
    force: bool,
) -> tuple[bool, str]:
    iso_year, iso_week, _ = now_local.isocalendar()
    week_key = f"{iso_year}-W{iso_week:02d}"
    if force:
        return True, week_key
    if not cfg.notifications.weekly_summary_enabled:
        return False, week_key
    if now_local.weekday() != cfg.notifications.weekly_summary_weekday:
        return False, week_key
    if now_local.hour < cfg.notifications.weekly_summary_min_hour:
        return False, week_key
    last_sent_week = storage.get_state("last_weekly_summary_iso_week")
    return last_sent_week != week_key, week_key


def _can_send_error_alert(cfg: AppConfig, storage: PriceStorage, now_utc: datetime) -> bool:
    if not cfg.notifications.error_alert_enabled:
        return False
    last_raw = storage.get_state("last_error_alert_at")
    if not last_raw:
        return True
    try:
        last_dt = datetime.fromisoformat(last_raw)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        return now_utc - last_dt >= timedelta(hours=cfg.notifications.error_alert_cooldown_hours)
    except ValueError:
        return True


def run_tracker(
    cfg: AppConfig,
    provider_override: str | None = None,
    dry_run: bool = False,
    no_save: bool = False,
    force_weekly_summary: bool = False,
    test_discord: bool = False,
    now_utc: datetime | None = None,
) -> int:
    primary_provider = (provider_override or cfg.provider.name).strip().lower()
    notifier = DiscordNotifier(cfg.discord_webhook_url)

    if test_discord:
        if dry_run:
            logger.info("[DRY-RUN] Would send Discord test message for provider=%s", primary_provider)
            return 0
        notifier.send_test_message(primary_provider, len(cfg.enabled_destinations))
        logger.info("Discord test message sent successfully.")
        return 0

    started_at = now_utc or datetime.now(timezone.utc)
    tz = ZoneInfo(cfg.notifications.timezone)
    now_local = started_at.astimezone(tz)
    today_local = now_local.date()
    scrape_date_str = today_local.isoformat()

    db_target: str | Path = ":memory:" if no_save else cfg.db_path
    with PriceStorage(db_target) as storage:
        run_slot_index = int(storage.get_state("run_counter") or "0")
        if not no_save:
            storage.set_state("run_counter", str(run_slot_index + 1), now=started_at)

        manager = ProviderManager(primary_provider, cfg.provider.fallback)
        total_quotes_saved = 0
        route_stats_list: list[RouteStats] = []
        pending_deals: list[DealAlert] = []
        route_errors: dict[str, str] = {}
        providers_used: set[str] = set()

        for dest in cfg.enabled_destinations:
            origin = dest.origin or cfg.search.origin
            route_id = f"{origin}-{dest.code}"
            min_sane = dest.min_sane_price or cfg.analytics.min_sane_price

            existing_count = storage.get_route_observation_count(
                route_id, cfg.analytics.stats_window_days, today_local
            )
            durations_this_run = (
                max(cfg.search.durations_per_run, cfg.search.bootstrap_durations)
                if existing_count < cfg.analytics.min_samples
                else cfg.search.durations_per_run
            )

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
                durations_per_run=durations_this_run,
                request_delay_sec=cfg.search.request_delay_sec,
                run_slot_index=run_slot_index,
            )

            valid_quotes = []
            try:
                raw_quotes, used_provider = manager.fetch_route_fares(query)
                providers_used.add(used_provider)
                valid_quotes = [
                    q
                    for q in raw_quotes
                    if q.price >= min_sane and q.outbound_date >= scrape_date_str
                ]
                saved = storage.save_quotes(valid_quotes, scrape_date=scrape_date_str)
                total_quotes_saved += saved
                logger.info(
                    "[%s] Fetched %d quotes (%d valid saved) via %s",
                    route_id,
                    len(raw_quotes),
                    saved,
                    used_provider,
                )
            except ProviderError as exc:
                route_errors[route_id] = str(exc)
                logger.error("[%s] Fetch failed: %s", route_id, exc)

            prices = storage.get_route_price_history(
                route_id, cfg.analytics.stats_window_days, today_local
            )
            best_quote = storage.get_latest_best_quote(route_id, today_local)
            week_ago_min = storage.get_week_ago_min_price(route_id, today_local)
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
            logger.info(
                "[%s] Stats: n=%d mean=%.0f sd=%.0f threshold=%.0f",
                route_id,
                stats.sample_count,
                stats.mean_price,
                stats.sd_price,
                stats.threshold_price,
            )

            candidates = detect_deals(
                new_quotes=valid_quotes,
                stats=stats,
                min_samples=cfg.analytics.min_samples,
                sd_multiplier=cfg.analytics.sd_multiplier,
                min_sane_price=min_sane,
            )
            for deal in candidates:
                should_send, is_drop = storage.should_send_alert(
                    route_id=deal.quote.route_id,
                    outbound_date=deal.quote.outbound_date,
                    return_date=deal.quote.return_date,
                    price=deal.quote.price,
                    cooldown_hours=cfg.analytics.alert_cooldown_hours,
                    re_alert_drop_pct=cfg.analytics.re_alert_drop_pct,
                    now=started_at,
                )
                if should_send:
                    pending_deals.append(
                        DealAlert(
                            quote=deal.quote,
                            stats=deal.stats,
                            z_score=deal.z_score,
                            discount_amount=deal.discount_amount,
                            discount_pct=deal.discount_pct,
                            is_price_drop_update=is_drop,
                        )
                    )

        notification_error: str | None = None

        if pending_deals:
            if dry_run:
                preview = DiscordNotifier.build_deal_embeds(pending_deals, generated_at=now_local)
                print("=== [DRY-RUN] Deal Alert Embeds ===")
                print(json.dumps(preview, ensure_ascii=False, indent=2))
            else:
                try:
                    notifier.send_deal_alerts(pending_deals, generated_at=now_local)
                    for deal in pending_deals:
                        storage.record_alert_sent(
                            route_id=deal.quote.route_id,
                            outbound_date=deal.quote.outbound_date,
                            return_date=deal.quote.return_date,
                            alerted_price=deal.quote.price,
                            threshold_price=deal.stats.threshold_price,
                            mean_price=deal.stats.mean_price,
                            sd_price=deal.stats.sd_price,
                            z_score=deal.z_score,
                            sent_at=started_at,
                        )
                    logger.info("Sent %d deal alert(s) to Discord.", len(pending_deals))
                except NotificationError as exc:
                    notification_error = str(exc)
                    logger.error("Failed to send deal alerts to Discord: %s", exc)

        if len(route_errors) == len(cfg.enabled_destinations):
            status = "failed"
        elif route_errors:
            status = "partial"
        else:
            status = "ok"

        finished_at = datetime.now(timezone.utc)
        combined_errors = "; ".join(f"{k}: {v}" for k, v in route_errors.items())
        if notification_error:
            combined_errors = f"{combined_errors}; discord: {notification_error}".lstrip("; ")

        storage.record_run_log(
            started_at=started_at,
            finished_at=finished_at,
            provider=",".join(sorted(providers_used)) or primary_provider,
            quotes_saved=total_quotes_saved,
            deals_found=len(pending_deals),
            status=status,
            error_message=combined_errors,
        )

        send_weekly, week_key = _should_send_weekly_summary(
            cfg, storage, now_local, force=force_weekly_summary
        )
        if send_weekly:
            health = storage.get_weekly_run_health(days=7, now=started_at)
            provider_label = ",".join(sorted(providers_used)) or primary_provider
            if dry_run:
                summary_preview = DiscordNotifier.build_weekly_summary_embeds(
                    route_stats_list=route_stats_list,
                    health=health,
                    provider_name=provider_label,
                    min_samples=cfg.analytics.min_samples,
                    generated_at=now_local,
                )
                print("=== [DRY-RUN] Weekly Summary Embeds ===")
                print(json.dumps(summary_preview, ensure_ascii=False, indent=2))
            else:
                try:
                    notifier.send_weekly_summary(
                        route_stats_list=route_stats_list,
                        health=health,
                        provider_name=provider_label,
                        min_samples=cfg.analytics.min_samples,
                        generated_at=now_local,
                    )
                    storage.set_state("last_weekly_summary_iso_week", week_key, now=started_at)
                    logger.info("Sent weekly summary for %s to Discord.", week_key)
                except NotificationError as exc:
                    notification_error = str(exc)
                    logger.error("Failed to send weekly summary to Discord: %s", exc)

        if status == "failed" and not dry_run and cfg.discord_webhook_url:
            if _can_send_error_alert(cfg, storage, started_at):
                details = "\n".join(f"{k}: {v}" for k, v in route_errors.items())
                try:
                    notifier.send_error_alert(
                        summary_msg=f"所有 {len(cfg.enabled_destinations)} 條追蹤路線皆抓取失敗。",
                        details=details,
                        provider_name=primary_provider,
                        generated_at=now_local,
                    )
                    storage.set_state("last_error_alert_at", started_at.isoformat(), now=started_at)
                except NotificationError as exc:
                    logger.error("Failed to send error alert to Discord: %s", exc)

        pruned = storage.prune_old_observations(cfg.analytics.retention_days, today_local)
        if pruned:
            logger.info("Pruned %d old observation row(s).", pruned)

        if not no_save:
            provider_summary = ",".join(sorted(providers_used)) or primary_provider
            _write_latest_summary(
                summary_path=cfg.summary_path,
                generated_at=now_local,
                provider_name=provider_summary,
                status=status,
                route_stats_list=route_stats_list,
                deals_sent=pending_deals,
                errors=route_errors,
            )
            export_market_data(
                cfg=cfg,
                storage=storage,
                route_stats_list=route_stats_list,
                provider_name=provider_summary,
                status=status,
                generated_at=now_local,
                today=today_local,
                output_path=cfg.market_data_path,
                is_demo=False,
            )

        if (status == "failed" or notification_error is not None) and not dry_run:
            return 1
        return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cfg = load_config(args.config)
    if args.export_demo_dashboard:
        payload = generate_demo_market_data(cfg, cfg.market_data_path)
        logger.info(
            "Exported demo dashboard market.json with %d routes to %s",
            len(payload["routes"]),
            cfg.market_data_path,
        )
        return 0
    if args.build_site:
        report = build_site(
            market_data_path=cfg.market_data_path,
            output_dir=cfg.market_data_path.parent.parent,
        )
        logger.info(
            "Built static site into %s with %d destination pages and %d shared deals.",
            report["output_dir"],
            len(report["qualifying"]),
            report["deals_count"],
        )
        return 0
    return run_tracker(
        cfg=cfg,
        provider_override=args.provider,
        dry_run=args.dry_run,
        no_save=args.no_save,
        force_weekly_summary=args.weekly_summary,
        test_discord=args.test_discord,
    )


if __name__ == "__main__":
    sys.exit(main())
