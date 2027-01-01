"""Tests for Discord webhook notifier and end-to-end tracker orchestration."""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from src.config import load_config
from src.main import run_tracker
from src.models import DealAlert, FareQuote, RouteStats
from src.notifier.discord import DiscordNotifier, _chunk_embeds


class _FakeHTTPResp:
    def __init__(self, status: int = 204) -> None:
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestDiscordNotifier(unittest.TestCase):
    def test_embed_chunking_over_10_embeds(self) -> None:
        embeds = [{"title": f"Item {i}", "description": "x" * 100} for i in range(13)]
        batches = _chunk_embeds(embeds)
        self.assertEqual(len(batches), 2)
        self.assertEqual(len(batches[0]), 10)
        self.assertEqual(len(batches[1]), 3)

    def test_weekly_summary_splits_many_routes(self) -> None:
        stats = [
            RouteStats(
                route_id=f"TPE-D{i:02d}",
                origin="TPE",
                destination=f"D{i:02d}",
                destination_name=f"Dest {i}",
                currency="TWD",
                sample_count=20,
                mean_price=20000.0,
                sd_price=2000.0,
                threshold_price=16000.0,
                min_price=15500.0,
                max_price=25000.0,
                best_quote=FareQuote(
                    route_id=f"TPE-D{i:02d}",
                    origin="TPE",
                    destination=f"D{i:02d}",
                    outbound_date="2027-02-01",
                    return_date="2027-02-06",
                    trip_days=5,
                    price=15500.0,
                    currency="TWD",
                    provider="mock",
                    fetched_at="2026-12-04T00:00:00+00:00",
                    booking_url="https://www.google.com/travel/flights",
                ),
                week_ago_min_price=18000.0,
            )
            for i in range(11)
        ]
        embeds = DiscordNotifier.build_weekly_summary_embeds(
            route_stats_list=stats,
            health={"total_runs": 14, "ok_runs": 14, "partial_runs": 0, "failed_runs": 0, "total_quotes": 500, "total_deals": 1},
            provider_name="google_flights_free",
            min_samples=15,
        )
        self.assertEqual(len(embeds), 2)
        self.assertEqual(len(embeds[0]["fields"]), 8)
        self.assertEqual(len(embeds[1]["fields"]), 3)

    def test_retries_on_http_429(self) -> None:
        attempts = {"count": 0}

        def fake_urlopen(req, timeout=20):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise HTTPError(
                    req.full_url,
                    429,
                    "Too Many Requests",
                    hdrs={"Retry-After": "0.1"},
                    fp=BytesIO(b'{"retry_after": 0.1}'),
                )
            return _FakeHTTPResp(204)

        deal = DealAlert(
            quote=FareQuote(
                route_id="TPE-CMB",
                origin="TPE",
                destination="CMB",
                outbound_date="2027-03-01",
                return_date="2027-03-08",
                trip_days=7,
                price=11000.0,
                currency="TWD",
                provider="mock",
                fetched_at="2026-12-04T00:00:00+00:00",
                booking_url="https://www.google.com/travel/flights",
            ),
            stats=RouteStats(
                route_id="TPE-CMB",
                origin="TPE",
                destination="CMB",
                destination_name="斯里蘭卡（可倫坡）",
                currency="TWD",
                sample_count=20,
                mean_price=21500.0,
                sd_price=1500.0,
                threshold_price=18500.0,
                min_price=11000.0,
                max_price=24000.0,
                best_quote=None,
                week_ago_min_price=None,
            ),
            z_score=-7.0,
            discount_amount=10500.0,
            discount_pct=48.8,
        )

        notifier = DiscordNotifier("https://discord.com/api/webhooks/123/abc")
        with patch("src.notifier.discord.urlopen", side_effect=fake_urlopen):
            with patch("src.notifier.discord.time.sleep", return_value=None):
                notifier.send_deal_alerts([deal])
        self.assertEqual(attempts["count"], 2)


class TestEndToEndPipeline(unittest.TestCase):
    def test_end_to_end_deal_cooldown_and_weekly_summary(self) -> None:
        repo_cfg = Path(__file__).resolve().parent.parent / "config.toml"
        sent_payloads: list[dict] = []

        def fake_urlopen(req, timeout=20):
            sent_payloads.append(json.loads(req.data.decode("utf-8")))
            return _FakeHTTPResp(204)

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            summary_path = Path(tmp) / "latest_summary.json"
            market_path = Path(tmp) / "market.json"

            with patch.dict(
                os.environ,
                {
                    "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/123/abc",
                    "FLIGHT_DB_PATH": str(db_path),
                    "FLIGHT_SUMMARY_PATH": str(summary_path),
                    "FLIGHT_MARKET_DATA_PATH": str(market_path),
                    "MOCK_INJECT_DEAL": "1",
                },
            ):
                cfg = load_config(repo_cfg)
                # Sunday 21:17 Asia/Taipei == 13:17 UTC on 2026-12-06
                sunday_evening_utc = datetime(2026, 12, 6, 13, 17, tzinfo=timezone.utc)
                with patch("src.notifier.discord.urlopen", side_effect=fake_urlopen):
                    code = run_tracker(cfg, provider_override="mock", now_utc=sunday_evening_utc)

                self.assertEqual(code, 0)
                self.assertTrue(summary_path.is_file())
                self.assertTrue(market_path.is_file())
                summary_data = json.loads(summary_path.read_text(encoding="utf-8"))
                self.assertEqual(summary_data["status"], "ok")
                # Mock injects a deal on CMB for every origin; the injected TPE-CMB deal must be present.
                # Non-injected routes may also cross -2 SD by mock noise, so only check the injected set.
                triggered_ids = {d["route_id"] for d in summary_data["deals_triggered"]}
                self.assertTrue({"TPE-CMB", "KHH-CMB", "RMQ-CMB"} <= triggered_ids)
                # Deal alerts and the weekly summary are both chunked into Discord messages (the summary
                # grows with the route count); every triggered deal must be sent once, and all
                # remaining messages must be weekly-summary chunks.
                summary_payloads = [p for p in sent_payloads if "每週機票價格趨勢摘要" in p["embeds"][0]["title"]]
                deal_payloads = [p for p in sent_payloads if p not in summary_payloads]
                self.assertGreaterEqual(len(summary_payloads), 1)
                self.assertEqual(
                    sum(len(p["embeds"]) for p in deal_payloads),
                    len(summary_data["deals_triggered"]),
                )

                # Run again 1 hour later on the same Sunday checking the same slot ->
                # deal cooldown and weekly summary ISO-week guard must both suppress duplicates
                from src.storage import PriceStorage

                with PriceStorage(db_path) as db:
                    db.set_state("run_counter", "0")

                sent_payloads.clear()
                with patch("src.notifier.discord.urlopen", side_effect=fake_urlopen):
                    code2 = run_tracker(
                        cfg,
                        provider_override="mock",
                        now_utc=datetime(2026, 12, 6, 14, 17, tzinfo=timezone.utc),
                    )
                self.assertEqual(code2, 0)
                self.assertEqual(len(sent_payloads), 0)

    def test_all_routes_failed_sends_error_alert_and_exits_nonzero(self) -> None:
        repo_cfg = Path(__file__).resolve().parent.parent / "config.toml"
        sent_payloads: list[dict] = []

        def fake_urlopen(req, timeout=20):
            sent_payloads.append(json.loads(req.data.decode("utf-8")))
            return _FakeHTTPResp(204)

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "err.db"
            summary_path = Path(tmp) / "summary.json"
            market_path = Path(tmp) / "market.json"
            with patch.dict(
                os.environ,
                {
                    "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/123/abc",
                    "FLIGHT_DB_PATH": str(db_path),
                    "FLIGHT_SUMMARY_PATH": str(summary_path),
                    "FLIGHT_MARKET_DATA_PATH": str(market_path),
                    "SERPAPI_API_KEY": "",
                },
            ):
                cfg = load_config(repo_cfg)
                with patch("src.notifier.discord.urlopen", side_effect=fake_urlopen):
                    code = run_tracker(
                        cfg,
                        provider_override="serpapi",
                        now_utc=datetime(2026, 12, 4, 1, 17, tzinfo=timezone.utc),
                    )
            self.assertEqual(code, 1)
            self.assertEqual(len(sent_payloads), 1)
            self.assertIn("執行異常通知", sent_payloads[0]["embeds"][0]["title"])


if __name__ == "__main__":
    unittest.main()
