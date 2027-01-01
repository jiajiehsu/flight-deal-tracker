"""Tests for custom route management CLI/helpers and configured_routes export."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from src.config import ConfigError, load_config
from src.dashboard_export import generate_demo_market_data
from src.manage_routes import (
    add_or_update_route,
    main as manage_routes_main,
    remove_route,
    set_route_enabled,
)

REPO_CONFIG = Path(__file__).resolve().parent.parent / "config.toml"


class TestManageRoutes(unittest.TestCase):
    def _copy_config(self, tmpdir: str) -> Path:
        target = Path(tmpdir) / "config.toml"
        shutil.copyfile(REPO_CONFIG, target)
        return target

    def test_add_custom_route_with_default_and_custom_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._copy_config(tmp)

            action1, r1 = add_or_update_route(
                cfg_path,
                destination="fuk",
                name="日本（福岡）",
                region="日韓熱門",
            )
            self.assertEqual(action1, "added")
            self.assertEqual(r1.code, "FUK")
            self.assertIsNone(r1.origin)

            # Same destination from a different origin (KHH) must coexist as a separate route
            action2, r2 = add_or_update_route(
                cfg_path,
                destination="fuk",
                origin="khh",
                name="高雄 → 福岡",
                region="日韓熱門",
                min_sane_price=3500,
            )
            self.assertEqual(action2, "added")
            self.assertEqual(r2.origin, "KHH")
            self.assertEqual(r2.min_sane_price, 3500)

            cfg = load_config(cfg_path)
            self.assertEqual(len(cfg.destinations), 30)
            # Non-destination config sections must remain intact
            self.assertEqual(cfg.search.origin, "TPE")
            self.assertEqual(cfg.analytics.sd_multiplier, 2.0)

            # Adding same (KHH, FUK) again updates in place rather than duplicating
            action3, r3 = add_or_update_route(
                cfg_path,
                destination="FUK",
                origin="KHH",
                name='高雄 "直飛" 福岡',
                region="日韓自訂",
            )
            self.assertEqual(action3, "updated")
            self.assertEqual(r3.name, '高雄 "直飛" 福岡')
            cfg_after = load_config(cfg_path)
            self.assertEqual(len(cfg_after.destinations), 30)

    def test_toggle_and_remove_route_and_protect_last_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._copy_config(tmp)

            disabled = set_route_enabled(cfg_path, destination="LHR", enabled=False)
            self.assertFalse(disabled.enabled)
            cfg = load_config(cfg_path)
            self.assertEqual(len(cfg.destinations), 28)
            self.assertEqual(len(cfg.enabled_destinations), 26)

            enabled = set_route_enabled(cfg_path, destination="LHR", enabled=True)
            self.assertTrue(enabled.enabled)

            removed = remove_route(cfg_path, destination="LHR")
            self.assertEqual(removed.code, "LHR")
            self.assertEqual(len(load_config(cfg_path).destinations), 27)

            # Removing a non-existent route raises ConfigError
            with self.assertRaises(ConfigError):
                remove_route(cfg_path, destination="ZZZ")

            # Disable all but one, then verify disabling/removing the last enabled route fails
            for d in list(load_config(cfg_path).destinations)[1:]:
                set_route_enabled(cfg_path, destination=d.code, enabled=False, origin=d.origin or "TPE")

            last_code = load_config(cfg_path).enabled_destinations[0].code
            with self.assertRaises(ConfigError):
                set_route_enabled(cfg_path, destination=last_code, enabled=False)
            with self.assertRaises(ConfigError):
                remove_route(cfg_path, destination=last_code)

    def test_validation_rejects_invalid_iata_or_same_origin_destination(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._copy_config(tmp)
            with self.assertRaises(ConfigError):
                add_or_update_route(cfg_path, destination="TOKYO")
            with self.assertRaises(ConfigError):
                add_or_update_route(cfg_path, destination="TPE", origin="TPE")

    def test_cli_add_list_remove_and_export_configured_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._copy_config(tmp)
            rc_add = manage_routes_main(
                [
                    "--config",
                    str(cfg_path),
                    "add",
                    "--origin",
                    "KHH",
                    "--destination",
                    "FUK",
                    "--name",
                    "高雄 → 福岡",
                    "--region",
                    "日韓熱門",
                ]
            )
            self.assertEqual(rc_add, 0)

            rc_disable = manage_routes_main(
                ["--config", str(cfg_path), "disable", "--destination", "TGD"]
            )
            self.assertEqual(rc_disable, 0)

            cfg = load_config(cfg_path)
            out_market = Path(tmp) / "market.json"
            payload = generate_demo_market_data(
                cfg,
                out_market,
                now_local=datetime(2026, 12, 4, 9, 17, tzinfo=timezone.utc),
            )
            # Active routes exclude disabled TGD, while configured_routes includes all 29
            self.assertEqual(len(payload["routes"]), 28)
            self.assertEqual(len(payload["configured_routes"]), 29)
            khh_fuk = [r for r in payload["configured_routes"] if r["route_id"] == "KHH-FUK"]
            tgd = [r for r in payload["configured_routes"] if r["route_id"] == "TPE-TGD"]
            self.assertEqual(len(khh_fuk), 1)
            self.assertTrue(khh_fuk[0]["enabled"])
            self.assertEqual(len(tgd), 1)
            self.assertFalse(tgd[0]["enabled"])

            parsed = json.loads(out_market.read_text(encoding="utf-8"))
            self.assertEqual(len(parsed["configured_routes"]), 29)


if __name__ == "__main__":
    unittest.main()
