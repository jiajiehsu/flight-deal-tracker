"""Tests for SQLite storage deduplication, alert cooldown, and -2 SD analytics."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import statistics
import unittest

from src.analytics import compute_route_stats, detect_deals
from src.models import FareQuote
from src.storage import PriceStorage


def _make_quote(
    out_date: str,
    ret_date: str,
    price: float,
    route_id: str = "TPE-CMB",
    trip_days: int = 7,
) -> FareQuote:
    return FareQuote(
        route_id=route_id,
        origin="TPE",
        destination=route_id.split("-")[1],
        outbound_date=out_date,
        return_date=ret_date,
        trip_days=trip_days,
        price=price,
        currency="TWD",
        provider="mock",
        fetched_at="2026-12-04T01:00:00+00:00",
        booking_url="https://www.google.com/travel/flights",
    )


class TestStorage(unittest.TestCase):
    def test_same_day_dedup_keeps_lower_price(self) -> None:
        today = date(2026, 12, 4)
        with PriceStorage(":memory:") as db:
            db.save_quotes([_make_quote("2027-02-01", "2027-02-08", 22000.0)], "2026-12-04")
            db.save_quotes([_make_quote("2027-02-01", "2027-02-08", 19500.0)], "2026-12-04")
            db.save_quotes([_make_quote("2027-02-01", "2027-02-08", 25000.0)], "2026-12-04")
            history = db.get_route_price_history("TPE-CMB", window_days=365, today=today)
            self.assertEqual(history, [19500.0])

    def test_window_and_past_outbound_filtering(self) -> None:
        today = date(2026, 12, 4)
        with PriceStorage(":memory:") as db:
            # Past outbound -> excluded from future price history
            db.save_quotes([_make_quote("2026-12-01", "2026-12-08", 15000.0)], "2026-11-20")
            # Too old scrape_date (> 365 days) -> excluded
            db.save_quotes([_make_quote("2027-01-10", "2027-01-17", 30000.0)], "2025-11-01")
            # Valid future observation within 365 days
            db.save_quotes([_make_quote("2027-01-10", "2027-01-17", 21000.0)], "2026-12-04")

            history = db.get_route_price_history("TPE-CMB", window_days=365, today=today)
            self.assertEqual(history, [21000.0])

    def test_cooldown_and_price_drop_re_alert(self) -> None:
        t0 = datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc)
        with PriceStorage(":memory:") as db:
            self.assertEqual(
                db.should_send_alert("TPE-CMB", "2027-03-01", "2027-03-08", 12000.0, 72, 5.0, t0),
                (True, False),
            )
            db.record_alert_sent("TPE-CMB", "2027-03-01", "2027-03-08", 12000.0, 14000.0, 21000.0, 3500.0, -2.57, t0)

            # 12h later, same price -> suppressed
            self.assertEqual(
                db.should_send_alert(
                    "TPE-CMB", "2027-03-01", "2027-03-08", 11800.0, 72, 5.0, t0 + timedelta(hours=12)
                ),
                (False, False),
            )
            # 12h later, dropped >= 5% (<= 11400) -> re-alert as price drop update
            self.assertEqual(
                db.should_send_alert(
                    "TPE-CMB", "2027-03-01", "2027-03-08", 11200.0, 72, 5.0, t0 + timedelta(hours=12)
                ),
                (True, True),
            )
            # 80h later (> 72h cooldown) -> normal alert allowed
            self.assertEqual(
                db.should_send_alert(
                    "TPE-CMB", "2027-03-01", "2027-03-08", 12000.0, 72, 5.0, t0 + timedelta(hours=80)
                ),
                (True, False),
            )

    def test_prune_and_week_ago_min_price(self) -> None:
        today = date(2026, 12, 14)
        with PriceStorage(":memory:") as db:
            db.save_quotes([_make_quote("2027-05-01", "2027-05-08", 22000.0)], "2025-01-01")
            db.save_quotes([_make_quote("2027-05-01", "2027-05-08", 20500.0)], "2026-12-06")
            db.save_quotes([_make_quote("2027-05-01", "2027-05-08", 19000.0)], "2026-12-14")

            week_ago = db.get_week_ago_min_price("TPE-CMB", today)
            self.assertEqual(week_ago, 20500.0)

            pruned = db.prune_old_observations(400, today)
            self.assertEqual(pruned, 1)


class TestAnalytics(unittest.TestCase):
    def test_compute_stats_and_detect_2sd_deal(self) -> None:
        baseline = [
            20000, 21000, 20500, 21500, 22000,
            19500, 20800, 21200, 20300, 21800,
            20100, 20900, 21400, 20600, 21100,
        ]
        # Corrupt low value (100) must be ignored
        prices = [float(p) for p in baseline] + [100.0]
        expected_mean = statistics.mean(baseline)
        expected_sd = statistics.stdev(baseline)
        expected_threshold = expected_mean - 2.0 * expected_sd

        stats = compute_route_stats(
            route_id="TPE-CMB",
            origin="TPE",
            destination="CMB",
            destination_name="斯里蘭卡（可倫坡）",
            currency="TWD",
            prices=prices,
            best_quote=None,
            week_ago_min_price=None,
            sd_multiplier=2.0,
            min_sane_price=1500,
        )
        self.assertEqual(stats.sample_count, 15)
        self.assertAlmostEqual(stats.mean_price, expected_mean, places=4)
        self.assertAlmostEqual(stats.sd_price, expected_sd, places=4)
        self.assertAlmostEqual(stats.threshold_price, expected_threshold, places=4)

        new_quotes = [
            _make_quote("2027-03-01", "2027-03-08", 20500.0),  # normal
            _make_quote("2027-04-01", "2027-04-08", 12000.0),  # < mean - 2*SD deal
            _make_quote("2027-04-01", "2027-04-08", 12500.0),  # duplicate pair, higher price
            _make_quote("2027-05-01", "2027-05-08", 500.0),    # corrupt < min_sane_price
        ]
        deals = detect_deals(new_quotes, stats, min_samples=15, sd_multiplier=2.0, min_sane_price=1500)
        self.assertEqual(len(deals), 1)
        self.assertEqual(deals[0].quote.price, 12000.0)
        self.assertLess(deals[0].z_score, -2.0)

    def test_no_deals_before_min_samples(self) -> None:
        stats = compute_route_stats(
            route_id="TPE-CMB",
            origin="TPE",
            destination="CMB",
            destination_name="Colombo",
            currency="TWD",
            prices=[20000.0, 22000.0, 10000.0],
            best_quote=None,
            week_ago_min_price=None,
            sd_multiplier=2.0,
            min_sane_price=1500,
        )
        deals = detect_deals(
            [_make_quote("2027-04-01", "2027-04-08", 10000.0)],
            stats,
            min_samples=15,
            sd_multiplier=2.0,
            min_sane_price=1500,
        )
        self.assertEqual(deals, [])


if __name__ == "__main__":
    unittest.main()
