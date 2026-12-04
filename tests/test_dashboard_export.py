"""Tests for dashboard storage queries, JSON export, and demo generation."""

from __future__ import annotations

from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.config import load_config
from src.dashboard_export import generate_demo_market_data
from src.main import run_tracker
from src.models import FareQuote
from src.storage import PriceStorage


def _q(out_date: str, ret_date: str, price: float, trip_days: int = 7) -> FareQuote:
    return FareQuote(
        route_id="TPE-CMB",
        origin="TPE",
        destination="CMB",
        outbound_date=out_date,
        return_date=ret_date,
        trip_days=trip_days,
        price=price,
        currency="TWD",
        provider="mock",
        fetched_at="2026-12-04T01:00:00+00:00",
        booking_url="https://www.google.com/travel/flights",
    )


class TestDashboardExport(unittest.TestCase):
    def test_storage_dashboard_queries(self) -> None:
        today = date(2026, 12, 4)
        with PriceStorage(":memory:") as db:
            db.save_quotes([_q("2027-02-01", "2027-02-08", 22000.0)], "2026-12-01")
            db.save_quotes([_q("2027-02-01", "2027-02-08", 19000.0)], "2026-12-04")
            db.save_quotes([_q("2027-02-10", "2027-02-17", 21000.0)], "2026-12-04")
            db.record_alert_sent(
                "TPE-CMB",
                "2027-02-01",
                "2027-02-08",
                19000.0,
                19500.0,
                22000.0,
                1250.0,
                -2.4,
                datetime(2026, 12, 4, 2, 0, tzinfo=timezone.utc),
            )

            latest = db.get_latest_route_quotes("TPE-CMB", today=today)
            self.assertEqual(len(latest), 2)
            self.assertEqual(latest[0].price, 19000.0)

            trend = db.get_route_daily_trend("TPE-CMB", today=today)
            self.assertEqual(len(trend), 2)
            self.assertEqual(trend[0]["date"], "2026-12-01")
            self.assertEqual(trend[1]["min_price"], 19000.0)

            alerts = db.get_recent_alerts()
            self.assertEqual(len(alerts), 1)
            self.assertEqual(alerts[0]["alerted_price"], 19000.0)

    def test_generate_demo_market_data_schema(self) -> None:
        repo_cfg = Path(__file__).resolve().parent.parent / "config.toml"
        cfg = load_config(repo_cfg)
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "market.json"
            payload = generate_demo_market_data(
                cfg,
                out_path,
                now_local=datetime(2026, 12, 4, 9, 17, tzinfo=timezone(offset=datetime.now().astimezone().utcoffset() or timezone.utc.utcoffset(None))),
            )
            self.assertTrue(out_path.is_file())
            parsed = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertTrue(parsed["is_demo"])
            self.assertEqual(len(parsed["routes"]), 10)
            self.assertEqual(parsed["routes"][0]["destination"], "CMB")
            self.assertGreater(len(parsed["routes"][0]["quotes"]), 100)
            self.assertEqual(len(parsed["routes"][0]["history"]), 14)
            self.assertGreater(len(parsed["recent_alerts"]), 0)
            self.assertEqual(payload["schema_version"], 1)

    def test_run_tracker_exports_live_market_json_and_respects_no_save(self) -> None:
        repo_cfg = Path(__file__).resolve().parent.parent / "config.toml"
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "run.db"
            summary_path = Path(tmp) / "summary.json"
            market_path = Path(tmp) / "market.json"
            with patch.dict(
                os.environ,
                {
                    "FLIGHT_DB_PATH": str(db_path),
                    "FLIGHT_SUMMARY_PATH": str(summary_path),
                    "FLIGHT_MARKET_DATA_PATH": str(market_path),
                    "MOCK_INJECT_DEAL": "0",
                },
            ):
                cfg = load_config(repo_cfg)
                # --no-save must not create market.json
                code_nosave = run_tracker(
                    cfg,
                    provider_override="mock",
                    dry_run=True,
                    no_save=True,
                    now_utc=datetime(2026, 12, 4, 1, 17, tzinfo=timezone.utc),
                )
                self.assertEqual(code_nosave, 0)
                self.assertFalse(market_path.exists())

                # Normal save writes non-demo market.json
                code_save = run_tracker(
                    cfg,
                    provider_override="mock",
                    dry_run=True,
                    no_save=False,
                    now_utc=datetime(2026, 12, 4, 1, 17, tzinfo=timezone.utc),
                )
                self.assertEqual(code_save, 0)
                self.assertTrue(market_path.is_file())
                exported = json.loads(market_path.read_text(encoding="utf-8"))
                self.assertFalse(exported["is_demo"])
                self.assertEqual(len(exported["routes"]), 10)


if __name__ == "__main__":
    unittest.main()
