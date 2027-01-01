"""Tests for configuration loading, validation, and rotating full-year sampling."""

from __future__ import annotations

from datetime import date
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.config import ConfigError, load_config
from src.sampling import (
    generate_calendar_windows,
    generate_sample_dates,
    select_durations_for_run,
)


class TestConfig(unittest.TestCase):
    def test_load_repo_config_defaults(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FLIGHT_PROVIDER", None)
            cfg = load_config(Path(__file__).resolve().parent.parent / "config.toml")
        self.assertEqual(cfg.search.origin, "TPE")
        self.assertEqual(cfg.search.trip_durations, [5, 6, 7, 8])
        self.assertEqual(cfg.search.max_stops, "ANY")
        self.assertEqual(cfg.search.currency, "TWD")
        self.assertEqual(cfg.provider.name, "google_flights_free")
        self.assertEqual(cfg.analytics.sd_multiplier, 2.0)
        # TPE origin (TGD disabled) + KHH origin + RMQ origin, each with the same 9 destinations
        tpe_dests = ["CMB", "ALA", "TAS", "UBN", "NRT", "KIX", "ICN", "BKK", "LHR"]
        self.assertEqual(
            [d.code for d in cfg.enabled_destinations],
            tpe_dests + tpe_dests + tpe_dests,
        )
        self.assertEqual(
            [d.origin or cfg.search.origin for d in cfg.enabled_destinations],
            ["TPE"] * 9 + ["KHH"] * 9 + ["RMQ"] * 9,
        )
        self.assertNotIn("TGD", [d.code for d in cfg.enabled_destinations])
        self.assertEqual(cfg.enabled_destinations[0].region, "南亞探索")
        self.assertEqual(cfg.market_data_path, Path("docs/data/market.json"))

    def test_env_overrides(self) -> None:
        repo_cfg = Path(__file__).resolve().parent.parent / "config.toml"
        with patch.dict(
            os.environ,
            {
                "FLIGHT_PROVIDER": "serpapi",
                "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/123/abc",
                "FLIGHT_DB_PATH": "/tmp/custom.db",
                "FLIGHT_MARKET_DATA_PATH": "/tmp/custom_market.json",
            },
        ):
            cfg = load_config(repo_cfg)
        self.assertEqual(cfg.provider.name, "serpapi")
        self.assertEqual(cfg.discord_webhook_url, "https://discord.com/api/webhooks/123/abc")
        self.assertEqual(cfg.db_path, Path("/tmp/custom.db"))
        self.assertEqual(cfg.market_data_path, Path("/tmp/custom_market.json"))

    def test_invalid_iata_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.toml"
            p.write_text(
                '[search]\norigin = "TAIPEI"\n[[destinations]]\ncode = "CMB"\nname = "Colombo"\n',
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_config(p)

    def test_invalid_timezone_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad_tz.toml"
            p.write_text(
                '[search]\norigin = "TPE"\n[notifications]\ntimezone = "Mars/Olympus"\n[[destinations]]\ncode = "CMB"\nname = "Colombo"\n',
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_config(p)


class TestSampling(unittest.TestCase):
    def test_generate_sample_dates_rotates_and_covers_all_days(self) -> None:
        today = date(2026, 12, 4)
        covered: set[date] = set()
        for slot in range(7):
            dates = generate_sample_dates(
                today=today,
                min_days_ahead=14,
                horizon_days=34,
                sample_step_days=7,
                run_slot_index=slot,
            )
            covered.update(dates)
        expected = {date(2026, 12, 4 + d) if 4 + d <= 31 else date(2027, 1, 4 + d - 31) for d in range(14, 35)}
        self.assertEqual(covered, expected)

    def test_select_durations_for_run_rotates(self) -> None:
        durations = [5, 6, 7, 8]
        picks = [select_durations_for_run(durations, 1, slot)[0] for slot in range(6)]
        self.assertEqual(picks, [5, 6, 7, 8, 5, 6])
        self.assertEqual(select_durations_for_run(durations, 4, 2), [5, 6, 7, 8])
        self.assertEqual(select_durations_for_run(durations, 2, 1), [7, 8])

    def test_generate_calendar_windows_contiguous_inclusive(self) -> None:
        today = date(2026, 1, 1)
        windows = generate_calendar_windows(today, min_days_ahead=10, horizon_days=135, window_days=60)
        self.assertEqual(len(windows), 3)
        self.assertEqual(windows[0], (date(2026, 1, 11), date(2026, 3, 11)))
        self.assertEqual(windows[1][0], date(2026, 3, 12))
        self.assertEqual(windows[-1][1], date(2026, 5, 16))


if __name__ == "__main__":
    unittest.main()
