"""Statistical analytics for computing annual mean, SD, and detecting deals."""

from __future__ import annotations

import statistics

from src.models import DealAlert, FareQuote, RouteStats


def compute_route_stats(
    route_id: str,
    origin: str,
    destination: str,
    destination_name: str,
    currency: str,
    prices: list[float],
    best_quote: FareQuote | None,
    week_ago_min_price: float | None,
    sd_multiplier: float,
    min_sane_price: int,
) -> RouteStats:
    """Compute annual mean, sample SD, and alert threshold from historical observations."""
    valid = [float(p) for p in prices if p >= min_sane_price]
    sample_count = len(valid)

    if sample_count == 0:
        return RouteStats(
            route_id=route_id,
            origin=origin,
            destination=destination,
            destination_name=destination_name,
            currency=currency,
            sample_count=0,
            mean_price=0.0,
            sd_price=0.0,
            threshold_price=0.0,
            min_price=0.0,
            max_price=0.0,
            best_quote=best_quote,
            week_ago_min_price=week_ago_min_price,
        )

    mean_price = statistics.mean(valid)
    sd_price = statistics.stdev(valid) if sample_count >= 2 else 0.0
    threshold_price = max(0.0, mean_price - sd_multiplier * sd_price)

    return RouteStats(
        route_id=route_id,
        origin=origin,
        destination=destination,
        destination_name=destination_name,
        currency=currency,
        sample_count=sample_count,
        mean_price=mean_price,
        sd_price=sd_price,
        threshold_price=threshold_price,
        min_price=min(valid),
        max_price=max(valid),
        best_quote=best_quote,
        week_ago_min_price=week_ago_min_price,
    )


def detect_deals(
    new_quotes: list[FareQuote],
    stats: RouteStats,
    min_samples: int,
    sd_multiplier: float,
    min_sane_price: int,
) -> list[DealAlert]:
    """Detect deals below mean - sd_multiplier * SD from the current run's quotes."""
    if stats.sample_count < min_samples or stats.sd_price <= 0:
        return []

    threshold = stats.mean_price - sd_multiplier * stats.sd_price

    best_by_pair: dict[tuple[str, str], FareQuote] = {}
    for quote in new_quotes:
        if quote.price < min_sane_price:
            continue
        if quote.price >= threshold:
            continue
        key = (quote.outbound_date, quote.return_date)
        existing = best_by_pair.get(key)
        if existing is None or quote.price < existing.price:
            best_by_pair[key] = quote

    alerts: list[DealAlert] = []
    for quote in best_by_pair.values():
        z_score = (quote.price - stats.mean_price) / stats.sd_price
        discount_amount = max(0.0, stats.mean_price - quote.price)
        discount_pct = (discount_amount / stats.mean_price * 100.0) if stats.mean_price > 0 else 0.0
        alerts.append(
            DealAlert(
                quote=quote,
                stats=stats,
                z_score=z_score,
                discount_amount=discount_amount,
                discount_pct=discount_pct,
            )
        )

    alerts.sort(key=lambda a: (a.quote.price, a.z_score))
    return alerts
