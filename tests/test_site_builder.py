"""Tests for static flight deal site generation, qualification, disclosures, and local HTTP preview."""

from __future__ import annotations

from functools import partial
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.request import urlopen

from src.site_builder import (
    CleanUrlStaticHandler,
    build_route_slug,
    build_site,
    evaluate_routes,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
REAL_MARKET_PATH = REPO_ROOT / "docs" / "data" / "market.json"


class TestSiteBuilder(unittest.TestCase):
    def test_slug_builder_matches_readable_seo_format(self) -> None:
        self.assertEqual(build_route_slug("TPE", "NRT"), "taipei-to-tokyo-cheap-flights")
        self.assertEqual(build_route_slug("TPE", "KIX"), "taipei-to-osaka-cheap-flights")
        self.assertEqual(build_route_slug("KHH", "ICN"), "kaohsiung-to-seoul-cheap-flights")
        self.assertEqual(build_route_slug("RMQ", "BKK"), "taichung-to-bangkok-cheap-flights")

    def test_evaluate_routes_on_real_repo_data(self) -> None:
        market = json.loads(REAL_MARKET_PATH.read_text(encoding="utf-8"))
        qualifying, excluded = evaluate_routes(market)

        # Must qualify between 5 and 10 complete destinations from real data
        self.assertGreaterEqual(len(qualifying), 5)
        self.assertLessEqual(len(qualifying), 10)
        self.assertEqual(len(qualifying), 9)

        qualifying_ids = {q.route_id for q in qualifying}
        self.assertIn("TPE-NRT", qualifying_ids)
        self.assertIn("TPE-KIX", qualifying_ids)
        self.assertIn("TPE-ICN", qualifying_ids)
        self.assertIn("TPE-BKK", qualifying_ids)
        self.assertIn("TPE-LHR", qualifying_ids)
        self.assertIn("TPE-CMB", qualifying_ids)

        # TPE-TGD currently has 0 observations and must be excluded rather than fabricated
        excluded_ids = {e.route_id for e in excluded}
        self.assertIn("TPE-TGD", excluded_ids)

    def test_build_site_renders_all_pages_with_real_data_ads_and_disclosures(self) -> None:
        template_path = REPO_ROOT / "docs" / "terminal" / "template.html"
        if not template_path.is_file():
            template_path = REPO_ROOT / "docs" / "index.html"

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "site"
            report = build_site(
                market_data_path=REAL_MARKET_PATH,
                output_dir=out_dir,
                terminal_template=template_path,
            )

            self.assertEqual(len(report["qualifying"]), 9)
            self.assertGreater(report["deals_count"], 100)

            # Verify shared deals.json honors missing origins honestly
            deals_json = json.loads((out_dir / "data" / "deals.json").read_text(encoding="utf-8"))
            origin_map = {o["code"]: o for o in deals_json["origins"]}
            self.assertEqual(set(origin_map.keys()), {"TPE", "KHH", "RMQ"})
            self.assertTrue(origin_map["TPE"]["has_data"])
            self.assertFalse(origin_map["KHH"]["has_data"])
            self.assertEqual(origin_map["KHH"]["deal_count"], 0)
            self.assertFalse(origin_map["RMQ"]["has_data"])
            self.assertEqual(origin_map["RMQ"]["deal_count"], 0)
            self.assertTrue(all(d["origin"] == "TPE" for d in deals_json["deals"]))
            self.assertFalse(any(d["destination"] == "TGD" for d in deals_json["deals"]))

            # Verify homepage filters, alert form, ad slots, and disclosures
            home_html = (out_dir / "index.html").read_text(encoding="utf-8")
            self.assertIn('data-filter-origin="TPE"', home_html)
            self.assertIn('data-filter-origin="KHH"', home_html)
            self.assertIn('data-filter-origin="RMQ"', home_html)
            self.assertIn('id="filter-destination"', home_html)
            self.assertIn("data-alert-form", home_html)
            self.assertIn("data-ad-slot=", home_html)
            self.assertIn("聯盟行銷", home_html)
            self.assertIn("隱私權聲明", home_html)

            # Verify every generated page has ad slots, affiliate disclosure, and privacy note
            html_pages = [
                out_dir / "index.html",
                out_dir / "privacy" / "index.html",
                out_dir / "terminal" / "index.html",
            ] + [out_dir / q["slug"] / "index.html" for q in report["qualifying"]]

            for page_path in html_pages:
                self.assertTrue(page_path.is_file(), f"Missing generated page: {page_path}")
                content = page_path.read_text(encoding="utf-8")
                self.assertIn("data-ad-slot=", content, f"Missing ad slot in {page_path}")
                self.assertIn("聯盟行銷", content, f"Missing affiliate disclosure in {page_path}")
                self.assertIn("隱私", content, f"Missing privacy note in {page_path}")

            # Verify destination page renders real fare data and affiliate links
            tokyo_html = (out_dir / "taipei-to-tokyo-cheap-flights" / "index.html").read_text(encoding="utf-8")
            self.assertIn("NT$ 7,366", tokyo_html)
            self.assertIn('rel="sponsored noopener noreferrer"', tokyo_html)
            self.assertIn("data-alert-form", tokyo_html)

            # Verify SEO files exist
            self.assertTrue((out_dir / "sitemap.xml").is_file())
            self.assertTrue((out_dir / "robots.txt").is_file())
            sitemap_txt = (out_dir / "sitemap.xml").read_text(encoding="utf-8")
            self.assertIn("/taipei-to-tokyo-cheap-flights/", sitemap_txt)

            # Verify local preview server returns HTTP 200 for all routes (with and without trailing slash)
            handler = partial(CleanUrlStaticHandler, directory=str(out_dir.resolve()))
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                paths_to_check = [
                    "/",
                    "/privacy/",
                    "/terminal/",
                    "/taipei-to-tokyo-cheap-flights",
                    "/taipei-to-tokyo-cheap-flights/",
                ] + [f"/{q['slug']}/" for q in report["qualifying"]]
                for p in paths_to_check:
                    with urlopen(f"http://127.0.0.1:{port}{p}", timeout=5) as resp:
                        self.assertEqual(resp.status, 200, f"Expected 200 for {p}")
                        body = resp.read().decode("utf-8")
                        self.assertIn("data-ad-slot=", body)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
