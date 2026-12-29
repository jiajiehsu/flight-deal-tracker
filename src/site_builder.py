"""Static site generator for the public-ready Taiwan flight deal website.

Reads real scraped fare data from docs/data/market.json (never invents prices),
selects qualifying destinations with complete historical data, and renders:
  - docs/index.html (public all-deals explorer + filters + alerts + ad slots)
  - docs/<origin>-to-<destination>-cheap-flights/index.html (SEO destination pages)
  - docs/privacy/index.html (privacy policy & affiliate disclosure)
  - docs/terminal/index.html (preserved Bollinger Band power-user terminal)
  - docs/data/deals.json (shared browser-filterable deal catalog)
  - docs/sitemap.xml & docs/robots.txt
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from functools import partial
import html
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import sys
from typing import Any
from urllib.parse import urlencode

REQUIRED_ORIGINS: list[dict[str, str]] = [
    {"code": "TPE", "slug": "taipei", "name_zh": "台北桃園", "name_en": "Taipei Taoyuan"},
    {"code": "KHH", "slug": "kaohsiung", "name_zh": "高雄小港", "name_en": "Kaohsiung"},
    {"code": "RMQ", "slug": "taichung", "name_zh": "台中清泉崗", "name_en": "Taichung"},
]

ORIGIN_META: dict[str, dict[str, str]] = {
    item["code"]: item for item in REQUIRED_ORIGINS
}
ORIGIN_META["TSA"] = {
    "code": "TSA",
    "slug": "taipei-songshan",
    "name_zh": "台北松山",
    "name_en": "Taipei Songshan",
}

DESTINATION_META: dict[str, dict[str, str]] = {
    "NRT": {
        "slug": "tokyo",
        "city_zh": "東京",
        "country_zh": "日本",
        "city_en": "Tokyo",
        "country_en": "Japan",
        "airport_zh": "東京成田機場",
    },
    "HND": {
        "slug": "tokyo-haneda",
        "city_zh": "東京羽田",
        "country_zh": "日本",
        "city_en": "Tokyo Haneda",
        "country_en": "Japan",
        "airport_zh": "東京羽田機場",
    },
    "KIX": {
        "slug": "osaka",
        "city_zh": "大阪",
        "country_zh": "日本",
        "city_en": "Osaka",
        "country_en": "Japan",
        "airport_zh": "大阪關西機場",
    },
    "ICN": {
        "slug": "seoul",
        "city_zh": "首爾",
        "country_zh": "韓國",
        "city_en": "Seoul",
        "country_en": "South Korea",
        "airport_zh": "首爾仁川機場",
    },
    "BKK": {
        "slug": "bangkok",
        "city_zh": "曼谷",
        "country_zh": "泰國",
        "city_en": "Bangkok",
        "country_en": "Thailand",
        "airport_zh": "曼谷蘇凡納布機場",
    },
    "LHR": {
        "slug": "london",
        "city_zh": "倫敦",
        "country_zh": "英國",
        "city_en": "London",
        "country_en": "United Kingdom",
        "airport_zh": "倫敦希斯洛機場",
    },
    "CMB": {
        "slug": "colombo",
        "city_zh": "可倫坡",
        "country_zh": "斯里蘭卡",
        "city_en": "Colombo",
        "country_en": "Sri Lanka",
        "airport_zh": "可倫坡班達拉奈克機場",
    },
    "ALA": {
        "slug": "almaty",
        "city_zh": "阿拉木圖",
        "country_zh": "哈薩克",
        "city_en": "Almaty",
        "country_en": "Kazakhstan",
        "airport_zh": "阿拉木圖國際機場",
    },
    "TAS": {
        "slug": "tashkent",
        "city_zh": "塔什干",
        "country_zh": "烏茲別克",
        "city_en": "Tashkent",
        "country_en": "Uzbekistan",
        "airport_zh": "塔什干國際機場",
    },
    "UBN": {
        "slug": "ulaanbaatar",
        "city_zh": "烏蘭巴托",
        "country_zh": "蒙古",
        "city_en": "Ulaanbaatar",
        "country_en": "Mongolia",
        "airport_zh": "成吉思汗國際機場",
    },
    "TGD": {
        "slug": "podgorica",
        "city_zh": "波德戈里察",
        "country_zh": "蒙特內哥羅",
        "city_en": "Podgorica",
        "country_en": "Montenegro",
        "airport_zh": "波德戈里察機場",
    },
    "FUK": {
        "slug": "fukuoka",
        "city_zh": "福岡",
        "country_zh": "日本",
        "city_en": "Fukuoka",
        "country_en": "Japan",
        "airport_zh": "福岡機場",
    },
    "CTS": {
        "slug": "sapporo",
        "city_zh": "札幌",
        "country_zh": "日本",
        "city_en": "Sapporo",
        "country_en": "Japan",
        "airport_zh": "札幌新千歲機場",
    },
    "CDG": {
        "slug": "paris",
        "city_zh": "巴黎",
        "country_zh": "法國",
        "city_en": "Paris",
        "country_en": "France",
        "airport_zh": "巴黎戴高樂機場",
    },
    "SIN": {
        "slug": "singapore",
        "city_zh": "新加坡",
        "country_zh": "新加坡",
        "city_en": "Singapore",
        "country_en": "Singapore",
        "airport_zh": "新加坡樟宜機場",
    },
    "SYD": {
        "slug": "sydney",
        "city_zh": "雪梨",
        "country_zh": "澳洲",
        "city_en": "Sydney",
        "country_en": "Australia",
        "airport_zh": "雪梨機場",
    },
    "SFO": {
        "slug": "san-francisco",
        "city_zh": "舊金山",
        "country_zh": "美國",
        "city_en": "San Francisco",
        "country_en": "United States",
        "airport_zh": "舊金山國際機場",
    },
}

MIN_QUALIFYING_SAMPLES = 15
MIN_QUALIFYING_QUOTES = 20
MIN_QUALIFYING_HISTORY_DAYS = 7
MAX_DESTINATION_PAGES = 10
DEALS_PER_ROUTE_SHARED = 30
DEALS_PER_DESTINATION_TABLE = 25

SITE_BRAND_ZH = "台灣機票低價雷達"
SITE_BRAND_EN = "Taiwan Flight Deal Radar"


@dataclass(frozen=True)
class RouteQualification:
    route_id: str
    origin: str
    destination: str
    name: str
    region: str
    slug: str
    qualifies: bool
    reason: str
    sample_count: int
    quote_count: int
    history_days: int
    months_covered: int
    durations: list[int]
    steal_count: int
    raw_route: dict[str, Any]


def esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def fmt_twd(amount: float | int | None) -> str:
    if amount is None:
        return "資料尚缺"
    return f"NT$ {round(float(amount)):,}"


def fmt_date_short(iso_str: str) -> str:
    if not iso_str:
        return "--"
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso_str


def get_origin_meta(code: str) -> dict[str, str]:
    c = code.strip().upper()
    return ORIGIN_META.get(
        c,
        {"code": c, "slug": c.lower(), "name_zh": c, "name_en": c},
    )


def get_dest_meta(code: str, fallback_name: str = "") -> dict[str, str]:
    c = code.strip().upper()
    if c in DESTINATION_META:
        return DESTINATION_META[c]
    label = fallback_name or c
    return {
        "slug": c.lower(),
        "city_zh": label,
        "country_zh": label,
        "city_en": c,
        "country_en": c,
        "airport_zh": label,
    }


def build_route_slug(origin: str, destination: str) -> str:
    o_slug = get_origin_meta(origin)["slug"]
    d_slug = get_dest_meta(destination)["slug"]
    return f"{o_slug}-to-{d_slug}-cheap-flights"


def build_skyscanner_url(origin: str, destination: str, outbound_date: str, return_date: str) -> str:
    out_compact = outbound_date.replace("-", "")[2:]
    ret_compact = return_date.replace("-", "")[2:]
    return (
        f"https://www.skyscanner.com.tw/transport/flights/"
        f"{origin.lower()}/{destination.lower()}/{out_compact}/{ret_compact}/"
        f"?currency=TWD&locale=zh-TW"
    )


def build_tripcom_url(origin: str, destination: str, outbound_date: str, return_date: str) -> str:
    params = urlencode(
        {
            "dcity": origin.lower(),
            "acity": destination.lower(),
            "ddate": outbound_date,
            "rdate": return_date,
            "flighttype": "rt",
            "class": "y",
            "curr": "TWD",
            "locale": "zh-TW",
        }
    )
    return f"https://tw.trip.com/flights/showfarefirst?{params}"


def build_google_flights_fallback(origin: str, destination: str, outbound_date: str, return_date: str) -> str:
    params = urlencode(
        {
            "q": f"Flights from {origin} to {destination} on {outbound_date} through {return_date}",
            "curr": "TWD",
            "hl": "zh-TW",
        }
    )
    return f"https://www.google.com/travel/flights?{params}"


def evaluate_routes(market: dict[str, Any]) -> tuple[list[RouteQualification], list[RouteQualification]]:
    """Evaluate all routes in market.json for data completeness.

    Returns (qualifying_routes, excluded_routes), with qualifying_routes sorted by
    completeness and capped at MAX_DESTINATION_PAGES.
    """
    all_evals: list[RouteQualification] = []
    for route in market.get("routes", []):
        origin = str(route.get("origin", "TPE")).upper()
        dest = str(route.get("destination", "")).upper()
        stats = route.get("stats") or {}
        quotes = route.get("quotes") or []
        history = route.get("history") or []
        best_quote = route.get("best_quote")

        sample_count = int(stats.get("sample_count") or 0)
        quote_count = len(quotes)
        history_days = len(history)
        months = sorted({str(q.get("outbound_date", ""))[:7] for q in quotes if q.get("outbound_date")})
        durations = sorted({int(q["trip_days"]) for q in quotes if q.get("trip_days") is not None})
        threshold = float(stats.get("threshold_price") or 0)
        sd_price = float(stats.get("sd_price") or 0)
        steal_count = sum(
            1 for q in quotes if sd_price > 0 and float(q.get("price") or 0) < threshold
        )

        reasons: list[str] = []
        if sample_count < MIN_QUALIFYING_SAMPLES:
            reasons.append(f"樣本數不足 ({sample_count} < {MIN_QUALIFYING_SAMPLES})")
        if quote_count < MIN_QUALIFYING_QUOTES:
            reasons.append(f"有效報價不足 ({quote_count} < {MIN_QUALIFYING_QUOTES})")
        if history_days < MIN_QUALIFYING_HISTORY_DAYS:
            reasons.append(f"歷史追蹤天數不足 ({history_days} < {MIN_QUALIFYING_HISTORY_DAYS})")
        if not best_quote:
            reasons.append("無最新最低報價")

        qualifies = len(reasons) == 0
        reason = (
            f"資料完整：{sample_count} 筆歷史樣本、{quote_count} 筆有效報價、{history_days} 天趨勢、涵蓋 {len(months)} 個月份"
            if qualifies
            else "資料尚缺：" + "；".join(reasons)
        )

        all_evals.append(
            RouteQualification(
                route_id=str(route.get("route_id", f"{origin}-{dest}")),
                origin=origin,
                destination=dest,
                name=str(route.get("name", dest)),
                region=str(route.get("region", "其他")),
                slug=build_route_slug(origin, dest),
                qualifies=qualifies,
                reason=reason,
                sample_count=sample_count,
                quote_count=quote_count,
                history_days=history_days,
                months_covered=len(months),
                durations=durations,
                steal_count=steal_count,
                raw_route=route,
            )
        )

    qualifying = [e for e in all_evals if e.qualifies]
    qualifying.sort(
        key=lambda e: (-e.sample_count, -e.months_covered, -e.history_days, e.route_id)
    )
    excluded = [e for e in all_evals if not e.qualifies]
    if len(qualifying) > MAX_DESTINATION_PAGES:
        excluded.extend(qualifying[MAX_DESTINATION_PAGES:])
        qualifying = qualifying[:MAX_DESTINATION_PAGES]
    return qualifying, excluded


def classify_deal_tier(price: float, mean_price: float, sd_price: float, threshold_price: float) -> str:
    if sd_price > 0 and price < threshold_price:
        return "steal"
    if sd_price > 0 and price <= mean_price - sd_price:
        return "great"
    if mean_price > 0 and price < mean_price:
        return "below_avg"
    return "normal"


def deal_tier_label(tier: str) -> tuple[str, str]:
    mapping = {
        "steal": ("破 -2 SD 破盤價", "badge-steal"),
        "great": ("超值低價 ≤ -1 SD", "badge-great"),
        "below_avg": ("低於年均價", "badge-below"),
        "normal": ("常態參考價", "badge-normal"),
    }
    return mapping.get(tier, ("參考價", "badge-normal"))


def build_shared_deals(qualifying: list[RouteQualification]) -> list[dict[str, Any]]:
    """Build one shared, normalized deal list from real repo quotes for browser filtering."""
    shared: list[dict[str, Any]] = []
    for rq in qualifying:
        route = rq.raw_route
        stats = route.get("stats") or {}
        mean_price = float(stats.get("mean_price") or 0)
        sd_price = float(stats.get("sd_price") or 0)
        threshold_price = float(stats.get("threshold_price") or 0)
        dest_meta = get_dest_meta(rq.destination, rq.name)
        origin_meta = get_origin_meta(rq.origin)

        # Deduplicate by (outbound_date, trip_days) keeping lowest price, then select top quotes
        # with good coverage across months and stay lengths.
        sorted_quotes = sorted(
            route.get("quotes") or [],
            key=lambda q: (float(q.get("price") or 1e12), str(q.get("outbound_date", ""))),
        )
        seen_outbound: dict[str, int] = defaultdict(int)
        picked: list[dict[str, Any]] = []
        for q in sorted_quotes:
            out_d = str(q.get("outbound_date", ""))
            if not out_d:
                continue
            # Keep at most 2 durations per outbound date so the feed shows diverse travel dates
            if seen_outbound[out_d] >= 2:
                continue
            seen_outbound[out_d] += 1
            picked.append(q)
            if len(picked) >= DEALS_PER_ROUTE_SHARED:
                break

        for q in picked:
            price = float(q["price"])
            out_d = str(q["outbound_date"])
            ret_d = str(q["return_date"])
            trip_days = int(q["trip_days"])
            z_score = round((price - mean_price) / sd_price, 2) if sd_price > 0 else None
            discount_pct = round((mean_price - price) / mean_price * 100.0, 1) if mean_price > 0 else 0.0
            savings = round(mean_price - price) if mean_price > 0 else 0
            tier = classify_deal_tier(price, mean_price, sd_price, threshold_price)
            booking_url = str(q.get("booking_url") or "") or build_google_flights_fallback(
                rq.origin, rq.destination, out_d, ret_d
            )
            shared.append(
                {
                    "id": f"{rq.route_id}:{out_d}:{trip_days}",
                    "route_id": rq.route_id,
                    "origin": rq.origin,
                    "origin_name": origin_meta["name_zh"],
                    "destination": rq.destination,
                    "destination_name": rq.name,
                    "city_zh": dest_meta["city_zh"],
                    "city_en": dest_meta["city_en"],
                    "country_zh": dest_meta["country_zh"],
                    "region": rq.region,
                    "slug": rq.slug,
                    "outbound_date": out_d,
                    "return_date": ret_d,
                    "month": out_d[:7],
                    "trip_days": trip_days,
                    "price": round(price),
                    "currency": "TWD",
                    "mean_price": round(mean_price),
                    "sd_price": round(sd_price),
                    "threshold_price": round(threshold_price),
                    "z_score": z_score,
                    "discount_pct": discount_pct,
                    "savings": savings,
                    "deal_tier": tier,
                    "airline": str(q.get("airline") or ""),
                    "stops": q.get("stops"),
                    "booking_url": booking_url,
                    "partner_skyscanner_url": build_skyscanner_url(rq.origin, rq.destination, out_d, ret_d),
                    "partner_tripcom_url": build_tripcom_url(rq.origin, rq.destination, out_d, ret_d),
                }
            )

    tier_rank = {"steal": 0, "great": 1, "below_avg": 2, "normal": 3}
    shared.sort(
        key=lambda d: (
            tier_rank.get(d["deal_tier"], 9),
            d["z_score"] if d["z_score"] is not None else 0.0,
            d["price"],
            d["outbound_date"],
        )
    )
    return shared


def compute_monthly_summary(quotes: list[dict[str, Any]], mean_price: float) -> list[dict[str, Any]]:
    by_month: dict[str, list[float]] = defaultdict(list)
    for q in quotes:
        out_d = str(q.get("outbound_date", ""))
        if len(out_d) >= 7:
            by_month[out_d[:7]].append(float(q["price"]))
    rows: list[dict[str, Any]] = []
    for month in sorted(by_month.keys()):
        prices = by_month[month]
        min_p = min(prices)
        avg_p = sum(prices) / len(prices)
        diff_pct = round((min_p - mean_price) / mean_price * 100.0, 1) if mean_price > 0 else 0.0
        rows.append(
            {
                "month": month,
                "min_price": round(min_p),
                "avg_price": round(avg_p),
                "count": len(prices),
                "diff_pct": diff_pct,
            }
        )
    return rows


def render_history_svg(history: list[dict[str, Any]], mean_price: float, threshold_price: float) -> str:
    """Render a crisp, zero-dependency inline SVG trend chart from real daily history."""
    if len(history) < 2:
        return '<p class="empty-note">歷史採集天數尚不足以繪製折線圖（目前資料尚缺）。</p>'

    width, height = 680, 210
    pad_l, pad_r, pad_t, pad_b = 62, 18, 18, 30
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b

    mins = [float(h["min_price"]) for h in history]
    avgs = [float(h["avg_price"]) for h in history]
    all_vals = mins + avgs + ([mean_price] if mean_price > 0 else []) + ([threshold_price] if threshold_price > 0 else [])
    y_min = max(0.0, min(all_vals) * 0.94)
    y_max = max(all_vals) * 1.05
    span = max(1.0, y_max - y_min)

    def x_for(idx: int) -> float:
        return pad_l + (idx / max(1, len(history) - 1)) * plot_w

    def y_for(val: float) -> float:
        return pad_t + ((y_max - val) / span) * plot_h

    min_pts = " ".join(f"{x_for(i):.1f},{y_for(v):.1f}" for i, v in enumerate(mins))
    avg_pts = " ".join(f"{x_for(i):.1f},{y_for(v):.1f}" for i, v in enumerate(avgs))

    grid_lines = []
    for step in range(4):
        val = y_min + (span * step) / 3
        y = y_for(val)
        label = f"{val/1000:.1f}k" if val >= 1000 else f"{round(val)}"
        grid_lines.append(
            f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width-pad_r}" y2="{y:.1f}" class="svg-grid" />'
            f'<text x="{pad_l-8}" y="{y+4:.1f}" text-anchor="end" class="svg-label">{esc(label)}</text>'
        )

    x_labels = []
    label_indices = sorted({0, len(history) // 2, len(history) - 1})
    for idx in label_indices:
        x_labels.append(
            f'<text x="{x_for(idx):.1f}" y="{height-8}" text-anchor="middle" class="svg-label">{esc(history[idx]["date"][5:])}</text>'
        )

    thresh_line = ""
    if threshold_price > 0 and y_min <= threshold_price <= y_max:
        yt = y_for(threshold_price)
        thresh_line = (
            f'<line x1="{pad_l}" y1="{yt:.1f}" x2="{width-pad_r}" y2="{yt:.1f}" class="svg-threshold" />'
            f'<text x="{width-pad_r-4}" y="{yt-5:.1f}" text-anchor="end" class="svg-threshold-label">-2 SD 門檻 {esc(fmt_twd(threshold_price))}</text>'
        )

    return (
        f'<svg class="trend-svg" viewBox="0 0 {width} {height}" role="img" aria-label="近期每日最低與平均票價走勢圖">'
        + "".join(grid_lines)
        + "".join(x_labels)
        + thresh_line
        + f'<polyline fill="none" class="svg-avg-line" points="{avg_pts}" />'
        + f'<polyline fill="none" class="svg-min-line" points="{min_pts}" />'
        + "</svg>"
    )


def render_ad_slot(slot_id: str, size_label: str, placement_label: str, variant: str = "leaderboard") -> str:
    return f"""
    <aside class="ad-slot ad-slot-{esc(variant)}" data-ad-slot="{esc(slot_id)}" data-ad-format="auto" aria-label="廣告版位">
      <div class="ad-slot-inner">
        <span class="ad-badge">廣告 · Ad</span>
        <span class="ad-copy">{esc(placement_label)} ({esc(size_label)}) — 預留給 Google AdSense / 聯播網，上線後啟用</span>
      </div>
    </aside>
    """.strip()


def render_affiliate_disclosure(root_prefix: str) -> str:
    return f"""
    <div class="disclosure-bar" role="note" aria-label="聯盟行銷與票價揭露">
      <strong>聯盟行銷與透明揭露：</strong>
      本站部分訂票連結（標示為合作比價連結）為聯盟行銷連結，若您透過連結完成預訂，本站可能獲得微薄佣金且<strong>不會增加您的購票成本</strong>。所有票價均自動擷取自公開航班搜尋資料，實際票價與行李規定請以航空公司或訂票平台結帳頁面為準。
      <a href="{esc(root_prefix)}privacy/#affiliate-disclosure">完整揭露與隱私說明</a>
    </div>
    """.strip()


def render_header(root_prefix: str, active_nav: str, updated_label: str, is_demo: bool) -> str:
    badge_text = "展示資料" if is_demo else "實測資料"
    badge_cls = "fresh-badge demo" if is_demo else "fresh-badge live"
    nav_items = [
        ("deals", f"{root_prefix}#deals", "所有優惠"),
        ("destinations", f"{root_prefix}#destinations", "熱門航線"),
        ("alerts", f"{root_prefix}#alerts", "降價提醒"),
        ("terminal", f"{root_prefix}terminal/", "進階看盤室"),
        ("privacy", f"{root_prefix}privacy/", "隱私與揭露"),
    ]
    nav_html = "".join(
        f'<a class="nav-link{" active" if key == active_nav else ""}" href="{esc(href)}">{esc(label)}</a>'
        for key, href, label in nav_items
    )
    return f"""
  <header class="site-header">
    <div class="container header-inner">
      <a class="brand-link" href="{esc(root_prefix)}">
        <span class="brand-mark" aria-hidden="true">✈</span>
        <span class="brand-text">
          <strong>{esc(SITE_BRAND_ZH)}</strong>
          <small>{esc(SITE_BRAND_EN)}</small>
        </span>
      </a>
      <nav class="main-nav" aria-label="主要導覽">
        {nav_html}
      </nav>
      <div class="header-meta">
        <span class="{badge_cls}">{badge_text}</span>
        <span class="updated-chip tabular" title="最後更新時間">更新 {esc(updated_label)}</span>
        <button id="btn-theme-toggle" type="button" class="theme-btn" aria-label="切換深淺色模式">深色模式</button>
      </div>
    </div>
  </header>
    """.strip()


def render_footer(root_prefix: str, qualifying: list[RouteQualification], updated_label: str) -> str:
    dest_links = "".join(
        f'<li><a href="{esc(root_prefix)}{esc(rq.slug)}/">{esc(get_origin_meta(rq.origin)["name_zh"][:2])}飛{esc(get_dest_meta(rq.destination, rq.name)["city_zh"])} ({esc(rq.origin)}→{esc(rq.destination)})</a></li>'
        for rq in qualifying
    )
    return f"""
  <div class="container footer-ad-wrap">
    {render_ad_slot("footer-banner", "728×90 / 320×100", "頁尾橫幅廣告版位", "leaderboard")}
  </div>
  <footer class="site-footer">
    <div class="container footer-grid">
      <div class="footer-col">
        <h3>{esc(SITE_BRAND_ZH)}</h3>
        <p class="footer-note">每日由 GitHub Actions 自動追蹤未來一年 5–8 天來回機票與歷史年均價基準，跌破年均 -2 SD 時同步推送 Discord 低價警報。</p>
        <p class="footer-note tabular">最新資料時間：{esc(updated_label)}（台幣 TWD、經濟艙 1 成人來回）</p>
      </div>
      <div class="footer-col">
        <h4>熱門便宜機票專頁</h4>
        <ul class="footer-links">
          {dest_links}
        </ul>
      </div>
      <div class="footer-col">
        <h4>聯盟揭露與隱私聲明</h4>
        <p class="footer-note" id="footer-affiliate-note">
          <strong>聯盟行銷揭露：</strong>本站透過展示型廣告與合作比價聯盟連結維持運作，經由合作連結訂票不會增加您的費用，所有低價排序皆依真實票價與歷史統計客觀計算。
        </p>
        <p class="footer-note" id="footer-privacy-note">
          <strong>隱私權聲明：</strong>本站不強制建立帳號、亦無任何付費收款機制。降價提醒表單僅蒐集您主動填寫的電子郵件與追蹤航線偏好；目前預覽版僅儲存在您的瀏覽器本機，待正式上線串接郵件服務後才會啟用寄送。
          <a href="{esc(root_prefix)}privacy/">閱讀完整隱私權政策</a>
        </p>
      </div>
    </div>
    <div class="container footer-bottom">
      <span>© 2026 {esc(SITE_BRAND_ZH)} · 僅供機票價格資訊參考，實際金額以訂票頁為準</span>
      <span class="footer-bottom-links">
        <a href="{esc(root_prefix)}">首頁</a>
        <a href="{esc(root_prefix)}terminal/">布林通道看盤室</a>
        <a href="{esc(root_prefix)}privacy/">隱私與聯盟揭露</a>
      </span>
    </div>
  </footer>
    """.strip()


def render_alert_signup_section(
    root_prefix: str,
    qualifying: list[RouteQualification],
    preselected_dest: str | None = None,
    heading: str = "訂閱降價提醒（免費，免註冊帳號）",
) -> str:
    origin_checks = "".join(
        f"""
        <label class="choice-pill">
          <input type="checkbox" name="alert_origins" value="{esc(o['code'])}"{" checked" if o["code"] == "TPE" else ""} />
          <span>{esc(o["code"])} {esc(o["name_zh"])}</span>
        </label>
        """.strip()
        for o in REQUIRED_ORIGINS
    )

    dest_checks = []
    for idx, rq in enumerate(qualifying):
        dm = get_dest_meta(rq.destination, rq.name)
        checked = (
            (preselected_dest is not None and rq.destination == preselected_dest)
            or (preselected_dest is None and idx < 3)
        )
        dest_checks.append(
            f"""
            <label class="choice-pill">
              <input type="checkbox" name="alert_destinations" value="{esc(rq.destination)}"{" checked" if checked else ""} />
              <span>{esc(dm["city_zh"])} ({esc(rq.destination)})</span>
            </label>
            """.strip()
        )

    return f"""
    <section id="alerts" class="section-card alert-section" aria-labelledby="alert-form-title">
      <div class="section-head">
        <div>
          <span class="eyebrow">PRICE-DROP ALERTS</span>
          <h2 id="alert-form-title">{esc(heading)}</h2>
          <p class="section-desc">選擇想追蹤的出發機場與目的地，當票價跌破歷史年均價基準時通知您。目前僅提供免費登記表單，無須付費、免建帳號。</p>
        </div>
      </div>

      <form class="alert-form" data-alert-form novalidate>
        <div class="form-row">
          <label class="field-label" for="alert-email">電子郵件 Email <span class="req">*</span></label>
          <input
            id="alert-email"
            name="email"
            type="email"
            class="text-input"
            placeholder="you@example.com"
            autocomplete="email"
            required
          />
          <p class="field-error hidden" data-error-for="email" role="alert"></p>
        </div>

        <fieldset class="form-fieldset">
          <legend class="field-label">出發機場（可複選） <span class="req">*</span></legend>
          <div class="choice-grid">
            {origin_checks}
          </div>
          <p class="field-hint">註：目前僅 TPE（台北桃園）已有完整歷史票價資料；若勾選 KHH（高雄）或 RMQ（台中），將於未來新增該機場追蹤時優先通知。</p>
          <p class="field-error hidden" data-error-for="origins" role="alert"></p>
        </fieldset>

        <fieldset class="form-fieldset">
          <div class="fieldset-header">
            <legend class="field-label">追蹤目的地（至少選 1 個） <span class="req">*</span></legend>
            <div class="mini-actions">
              <button type="button" class="text-btn" data-alert-select="all">全選</button>
              <button type="button" class="text-btn" data-alert-select="clear">清除</button>
            </div>
          </div>
          <div class="choice-grid">
            {"".join(dest_checks)}
          </div>
          <p class="field-error hidden" data-error-for="destinations" role="alert"></p>
        </fieldset>

        <div class="form-row form-row-inline">
          <div class="inline-field">
            <label class="field-label" for="alert-threshold">提醒門檻</label>
            <select id="alert-threshold" name="threshold" class="select-input">
              <option value="2sd">僅限破盤特價（低於年均 -2 SD）</option>
              <option value="1sd" selected>超值低價（低於年均 -1 SD 或 15% 以上）</option>
              <option value="weekly">每週最低價精選摘要</option>
            </select>
          </div>
          <div class="inline-field">
            <label class="field-label" for="alert-max-price">預算上限（選填，TWD）</label>
            <input
              id="alert-max-price"
              name="max_price"
              type="number"
              min="1500"
              max="200000"
              step="500"
              class="text-input"
              placeholder="例如 10000"
            />
            <p class="field-error hidden" data-error-for="max_price" role="alert"></p>
          </div>
        </div>

        <div class="form-row">
          <label class="consent-check">
            <input type="checkbox" name="consent" required />
            <span>我同意本站依據 <a href="{esc(root_prefix)}privacy/">隱私權聲明</a> 紀錄上述降價提醒偏好，且可隨時取消訂閱。</span>
          </label>
          <p class="field-error hidden" data-error-for="consent" role="alert"></p>
        </div>

        <div class="form-submit-row">
          <button type="submit" class="btn btn-primary btn-lg">追蹤降價提醒</button>
          <span class="privacy-micro">我們不會販售您的 Email，無付費方案亦無須密碼。</span>
        </div>

        <div class="form-status hidden" data-form-status role="status" aria-live="polite"></div>
      </form>
    </section>
    """.strip()


def render_deal_card_html(deal: dict[str, Any], root_prefix: str) -> str:
    tier_text, tier_cls = deal_tier_label(deal["deal_tier"])
    z_val = deal.get("z_score")
    z_label = f"{z_val:+.2f} SD" if z_val is not None else "統計中"
    disc = deal.get("discount_pct") or 0
    if disc > 0:
        saving_text = f"低於年均 {disc:.1f}%（省 {fmt_twd(deal['savings'])}）"
    elif disc < 0:
        saving_text = f"高於年均 {abs(disc):.1f}%"
    else:
        saving_text = "接近歷史年均價"

    airline_txt = deal["airline"] if deal.get("airline") else "未提供（依查票頁）"
    stops_val = deal.get("stops")
    if stops_val is None:
        stops_txt = "未提供"
    elif stops_val == 0:
        stops_txt = "直飛"
    else:
        stops_txt = f"轉機 {stops_val} 次"

    return f"""
    <article class="deal-card" data-origin="{esc(deal['origin'])}" data-destination="{esc(deal['destination'])}" data-days="{esc(deal['trip_days'])}" data-tier="{esc(deal['deal_tier'])}">
      <div class="deal-card-top">
        <div>
          <div class="deal-route-meta">
            <span class="route-pill tabular">{esc(deal['origin'])} → {esc(deal['destination'])}</span>
            <span class="region-pill">{esc(deal['region'])}</span>
            <span class="deal-badge {tier_cls}">{esc(tier_text)}</span>
          </div>
          <h3 class="deal-title">
            <a href="{esc(root_prefix)}{esc(deal['slug'])}/">{esc(deal['city_zh'])} · {esc(deal['destination_name'])}</a>
          </h3>
        </div>
        <div class="deal-price-box tabular">
          <div class="deal-price">{esc(fmt_twd(deal['price']))}</div>
          <div class="deal-mean">年均 {esc(fmt_twd(deal['mean_price']))} · {esc(z_label)}</div>
        </div>
      </div>

      <div class="deal-details tabular">
        <span>📅 {esc(deal['outbound_date'])} → {esc(deal['return_date'])}（{esc(deal['trip_days'])} 天來回）</span>
        <span>📉 {esc(saving_text)}</span>
        <span>✈ 航空：{esc(airline_txt)} · 轉機：{esc(stops_txt)}</span>
      </div>

      <div class="deal-actions">
        <a class="btn btn-primary btn-sm" href="{esc(deal['booking_url'])}" target="_blank" rel="noopener noreferrer">Google Flights 查票 ↗</a>
        <a class="btn btn-partner btn-sm" data-affiliate-partner="skyscanner" href="{esc(deal['partner_skyscanner_url'])}" target="_blank" rel="sponsored noopener noreferrer">Skyscanner 合作比價 ↗</a>
        <a class="btn btn-partner btn-sm" data-affiliate-partner="tripcom" href="{esc(deal['partner_tripcom_url'])}" target="_blank" rel="sponsored noopener noreferrer">Trip.com 合作比價 ↗</a>
        <a class="btn btn-ghost btn-sm" href="{esc(root_prefix)}{esc(deal['slug'])}/">航線分析頁 →</a>
      </div>
    </article>
    """.strip()


def render_homepage(
    market: dict[str, Any],
    qualifying: list[RouteQualification],
    excluded: list[RouteQualification],
    shared_deals: list[dict[str, Any]],
    base_url: str,
) -> str:
    updated_label = fmt_date_short(str(market.get("generated_at", "")))
    is_demo = bool(market.get("is_demo", False))
    total_quotes = sum(q.quote_count for q in qualifying)
    cheapest_deal = min(shared_deals, key=lambda d: d["price"]) if shared_deals else None
    below_avg_count = sum(1 for d in shared_deals if d["deal_tier"] in {"steal", "great", "below_avg"})
    steal_count = sum(1 for d in shared_deals if d["deal_tier"] == "steal")

    origin_counts: dict[str, int] = defaultdict(int)
    for d in shared_deals:
        origin_counts[d["origin"]] += 1

    origin_buttons = [
        f'<button type="button" class="filter-pill active" data-filter-origin="ALL" aria-pressed="true">全部出發地 <span class="count-pill tabular">{len(shared_deals)}</span></button>'
    ]
    for orig in REQUIRED_ORIGINS:
        code = orig["code"]
        cnt = origin_counts.get(code, 0)
        suffix = f"{cnt}" if cnt > 0 else "0 · 尚缺"
        origin_buttons.append(
            f'<button type="button" class="filter-pill" data-filter-origin="{esc(code)}" aria-pressed="false">{esc(code)} {esc(orig["name_zh"])} <span class="count-pill tabular">{esc(suffix)}</span></button>'
        )

    dest_options = ['<option value="ALL">全部目的地（所有已追蹤航線）</option>']
    for rq in qualifying:
        dm = get_dest_meta(rq.destination, rq.name)
        dest_options.append(
            f'<option value="{esc(rq.destination)}">{esc(dm["city_zh"])} ({esc(rq.destination)}) — {esc(rq.name)}</option>'
        )
    for ex in excluded:
        dm = get_dest_meta(ex.destination, ex.name)
        dest_options.append(
            f'<option value="{esc(ex.destination)}">{esc(dm["city_zh"])} ({esc(ex.destination)}) — 資料尚缺 (0 筆)</option>'
        )

    initial_cards = "\n".join(render_deal_card_html(d, "./") for d in shared_deals[:12])

    dest_cards = []
    for rq in qualifying:
        dm = get_dest_meta(rq.destination, rq.name)
        st = rq.raw_route.get("stats") or {}
        best = rq.raw_route.get("best_quote") or {}
        best_price = best.get("price")
        mean_price = st.get("mean_price") or 0
        disc_pct = round((mean_price - best_price) / mean_price * 100.0, 1) if best_price and mean_price else 0
        badge = (
            f'<span class="deal-badge badge-steal">含 {rq.steal_count} 筆破 -2 SD 買點</span>'
            if rq.steal_count > 0
            else f'<span class="deal-badge badge-below">低於年均 {disc_pct:.1f}%</span>'
        )
        dest_cards.append(
            f"""
            <article class="dest-card">
              <div class="dest-card-head">
                <div>
                  <span class="route-pill tabular">{esc(rq.origin)} → {esc(rq.destination)}</span>
                  <span class="region-pill">{esc(rq.region)}</span>
                </div>
                {badge}
              </div>
              <h3><a href="./{esc(rq.slug)}/">台北飛{esc(dm["city_zh"])}便宜機票</a></h3>
              <p class="dest-sub">{esc(rq.name)} · {esc(dm["city_en"])}, {esc(dm["country_en"])}</p>
              <div class="dest-stats tabular">
                <div><span>近期最低</span><strong>{esc(fmt_twd(best_price))}</strong></div>
                <div><span>歷史年均</span><strong>{esc(fmt_twd(mean_price))}</strong></div>
                <div><span>-2 SD 門檻</span><strong class="text-buy">{esc(fmt_twd(st.get("threshold_price")))}</strong></div>
              </div>
              <p class="dest-meta tabular">樣本 {rq.sample_count} 筆 · 有效報價 {rq.quote_count} 筆 · 涵蓋 {rq.months_covered} 個月 · {rq.history_days} 天歷史</p>
              <div class="dest-card-foot">
                <a class="btn btn-secondary btn-sm" href="./{esc(rq.slug)}/">查看 {esc(dm["city_zh"])} 低價行情 →</a>
              </div>
            </article>
            """.strip()
        )

    missing_items = []
    for ex in excluded:
        missing_items.append(
            f"<li><strong>{esc(ex.route_id)} {esc(ex.name)}</strong>：{esc(ex.reason)}（未建立目的地專頁，亦不虛構票價）</li>"
        )
    for orig in REQUIRED_ORIGINS:
        if origin_counts.get(orig["code"], 0) == 0:
            missing_items.append(
                f"<li><strong>{esc(orig['code'])}（{esc(orig['name_zh'])}）出發航線</strong>：目前資料庫尚無 {esc(orig['code'])} 出發報價（0 筆），篩選器已預留並誠實標示為資料尚缺。</li>"
            )

    missing_block = ""
    if missing_items:
        missing_block = f"""
        <div class="missing-data-box" role="note">
          <h3>資料完整度與缺漏透明說明</h3>
          <ul>{"".join(missing_items)}</ul>
          <p class="muted-sm">註：目前免費航班來源未回傳航空公司代碼與轉機次數，因此所有卡片皆誠實標示「未提供」，絕不捏造資料。</p>
        </div>
        """.strip()

    canonical_tag = f'<link rel="canonical" href="{esc(base_url)}/" />' if base_url else ""
    og_url = f'<meta property="og:url" content="{esc(base_url)}/" />' if base_url else ""
    json_ld = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": SITE_BRAND_ZH,
            "alternateName": SITE_BRAND_EN,
            "description": "台灣出發（TPE、KHH、RMQ）便宜機票每日監控與年均價 -2 SD 破盤低價雷達。",
            **({"url": f"{base_url}/"} if base_url else {}),
        },
        ensure_ascii=False,
    )

    return f"""<!DOCTYPE html>
<html lang="zh-Hant" data-theme="light">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc(SITE_BRAND_ZH)} — 台灣出發便宜機票即時比價與年均 -2 SD 低價監控</title>
  <meta name="description" content="瀏覽台灣出發（TPE 桃園、KHH 高雄、RMQ 台中）飛東京、大阪、首爾、曼谷、倫敦與中南亞探索航線的真實來回票價、年均價比較與降價提醒。" />
  {canonical_tag}
  <meta property="og:type" content="website" />
  <meta property="og:title" content="{esc(SITE_BRAND_ZH)} — 台灣出發便宜機票低價監控" />
  <meta property="og:description" content="自動追蹤未來一年 5–8 天來回票價，依歷史年均價與標準差標出真正划算的機票買點。" />
  {og_url}
  <link rel="icon" type="image/svg+xml" href="./favicon.svg" />
  <link rel="stylesheet" href="./site.css" />
  <script type="application/ld+json">{json_ld}</script>
</head>
<body data-page="home" data-root="./" data-deals-url="./data/deals.json">
  {render_header("./", "deals", updated_label, is_demo)}

  <main class="container page-main">
    <section class="hero-card">
      <div class="hero-copy">
        <span class="eyebrow">TAIWAN FLIGHT DEAL RADAR · 5–8 天來回票價雷達</span>
        <h1>一眼找出台灣出發真正划算的便宜機票</h1>
        <p class="hero-lead">每天自動掃描未來一年來回機票並計算歷史年均價與標準差（Mean ± 2 SD），所有價格均來自真實追蹤紀錄，不造假、不灌水。</p>
        <div class="hero-cta">
          <a class="btn btn-primary btn-lg" href="#deals">立即瀏覽所有優惠</a>
          <a class="btn btn-secondary btn-lg" href="#alerts">訂閱免費降價提醒</a>
        </div>
      </div>
      <div class="hero-kpis tabular">
        <div class="kpi-tile">
          <span class="kpi-label">完整資料航線</span>
          <strong>{len(qualifying)} 條</strong>
          <small>共 {total_quotes:,} 筆有效報價</small>
        </div>
        <div class="kpi-tile">
          <span class="kpi-label">目前全站最低</span>
          <strong class="text-buy">{esc(fmt_twd(cheapest_deal["price"] if cheapest_deal else None))}</strong>
          <small>{esc(f'{cheapest_deal["origin"]}→{cheapest_deal["destination"]} ({cheapest_deal["city_zh"]})' if cheapest_deal else "資料尚缺")}</small>
        </div>
        <div class="kpi-tile">
          <span class="kpi-label">低於年均優惠</span>
          <strong>{below_avg_count} 筆</strong>
          <small>含 {steal_count} 筆破 -2 SD 破盤價</small>
        </div>
        <div class="kpi-tile">
          <span class="kpi-label">資料來源與頻率</span>
          <strong>每日 2 次</strong>
          <small>{esc(market.get("provider", "google_flights_free"))}</small>
        </div>
      </div>
    </section>

    {render_ad_slot("top-leaderboard", "728×90 / 320×100", "頁首展示廣告版位", "leaderboard")}

    {render_affiliate_disclosure("./")}

    <section id="deals" class="section-card" aria-labelledby="deals-heading">
      <div class="section-head">
        <div>
          <span class="eyebrow">ALL CURRENT DEALS</span>
          <h2 id="deals-heading">所有最新機票優惠（單一清單即時篩選）</h2>
          <p class="section-desc">預設顯示全部最新優惠，可在瀏覽器即時依出發機場（TPE / KHH / RMQ）、目的地、停留天數與折扣等級篩選。</p>
        </div>
        <div class="result-counter tabular" id="deals-result-count">顯示 {min(12, len(shared_deals))} / 共 {len(shared_deals)} 筆精選報價</div>
      </div>

      <div class="filter-bar" role="region" aria-label="優惠篩選工具列">
        <div class="filter-group">
          <span class="filter-label">出發機場</span>
          <div class="pill-row" id="origin-filter-pills">
            {"".join(origin_buttons)}
          </div>
        </div>

        <div class="filter-controls-grid">
          <label class="control-field">
            <span>目的地</span>
            <select id="filter-destination" class="select-input">
              {"".join(dest_options)}
            </select>
          </label>
          <label class="control-field">
            <span>停留天數</span>
            <select id="filter-days" class="select-input">
              <option value="ALL">全部天數 (5–8 天)</option>
              <option value="5">5 天</option>
              <option value="6">6 天</option>
              <option value="7">7 天</option>
              <option value="8">8 天</option>
            </select>
          </label>
          <label class="control-field">
            <span>優惠等級</span>
            <select id="filter-tier" class="select-input">
              <option value="ALL">全部優惠</option>
              <option value="steal">僅看破 -2 SD 破盤價</option>
              <option value="great">超值買點（≤ -1 SD）</option>
              <option value="below_avg">所有低於年均價</option>
            </select>
          </label>
          <label class="control-field">
            <span>排序方式</span>
            <select id="filter-sort" class="select-input">
              <option value="value">最划算優先（Z-Score）</option>
              <option value="price_asc">票價由低到高</option>
              <option value="date_asc">出發日由近到遠</option>
              <option value="discount_desc">折扣幅度最大</option>
            </select>
          </label>
          <label class="control-field">
            <span>關鍵字</span>
            <input id="filter-search" type="search" class="text-input" placeholder="搜尋東京、NRT、2027-09…" />
          </label>
        </div>

        <div class="filter-footer">
          <span id="active-filter-summary" class="muted-sm">目前條件：全部出發地 · 全部目的地</span>
          <button id="btn-reset-filters" type="button" class="text-btn">重設全部篩選</button>
        </div>
      </div>

      <div id="deals-list" class="deals-grid">
        {initial_cards}
      </div>

      <div id="deals-empty-state" class="empty-state hidden" role="status"></div>

      <div class="load-more-wrap">
        <button id="btn-load-more" type="button" class="btn btn-secondary{" hidden" if len(shared_deals) <= 12 else ""}">
          載入更多優惠
        </button>
      </div>
    </section>

    {render_ad_slot("in-feed-deals", "336×280 / Responsive", "優惠清單下方展示廣告版位", "infeed")}

    <section id="destinations" class="section-card" aria-labelledby="destinations-heading">
      <div class="section-head">
        <div>
          <span class="eyebrow">POPULAR DESTINATIONS · SEO GUIDES</span>
          <h2 id="destinations-heading">熱門目的地便宜機票專頁（{len(qualifying)} 個資料完整航線）</h2>
          <p class="section-desc">以下 {len(qualifying)} 條航線皆通過資料完整度門檻（至少 {MIN_QUALIFYING_SAMPLES} 筆歷史樣本、{MIN_QUALIFYING_QUOTES} 筆有效未來報價與 {MIN_QUALIFYING_HISTORY_DAYS} 天歷史紀錄），提供獨立航線行情與月份分析。</p>
        </div>
      </div>
      <div class="dest-grid">
        {"".join(dest_cards)}
      </div>
      {missing_block}
    </section>

    {render_alert_signup_section("./", qualifying)}
  </main>

  {render_footer("./", qualifying, updated_label)}
  <script src="./site-config.js"></script>
  <script src="./site.js"></script>
</body>
</html>
"""


def render_destination_page(
    rq: RouteQualification,
    market: dict[str, Any],
    qualifying: list[RouteQualification],
    base_url: str,
) -> str:
    root_prefix = "../"
    updated_label = fmt_date_short(str(market.get("generated_at", "")))
    is_demo = bool(market.get("is_demo", False))
    route = rq.raw_route
    stats = route.get("stats") or {}
    quotes = route.get("quotes") or []
    history = route.get("history") or []
    best = route.get("best_quote") or {}
    dm = get_dest_meta(rq.destination, rq.name)
    om = get_origin_meta(rq.origin)

    mean_price = float(stats.get("mean_price") or 0)
    sd_price = float(stats.get("sd_price") or 0)
    threshold_price = float(stats.get("threshold_price") or 0)
    best_price = float(best.get("price") or stats.get("min_price") or 0)
    best_out = str(best.get("outbound_date") or "")
    best_ret = str(best.get("return_date") or "")
    best_days = best.get("trip_days") or ""
    best_url = str(best.get("booking_url") or "") or (
        build_google_flights_fallback(rq.origin, rq.destination, best_out, best_ret)
        if best_out and best_ret
        else "https://www.google.com/travel/flights"
    )
    week_pct = stats.get("week_change_pct")
    week_text = (
        f"較 7 天前 {week_pct:+.1f}%"
        if week_pct is not None
        else "7 日趨勢累積中"
    )

    # Top cheapest quotes for this destination
    cheapest_quotes = sorted(
        quotes,
        key=lambda q: (float(q.get("price") or 1e12), str(q.get("outbound_date", ""))),
    )[:DEALS_PER_DESTINATION_TABLE]

    quote_rows = []
    for q in cheapest_quotes:
        p = float(q["price"])
        out_d = str(q["outbound_date"])
        ret_d = str(q["return_date"])
        days = int(q["trip_days"])
        tier = classify_deal_tier(p, mean_price, sd_price, threshold_price)
        tier_txt, tier_cls = deal_tier_label(tier)
        diff_pct = round((p - mean_price) / mean_price * 100.0, 1) if mean_price > 0 else 0.0
        airline_txt = str(q.get("airline") or "") or "未提供"
        stops_val = q.get("stops")
        stops_txt = "未提供" if stops_val is None else ("直飛" if stops_val == 0 else f"轉機 {stops_val} 次")
        q_url = str(q.get("booking_url") or "") or build_google_flights_fallback(
            rq.origin, rq.destination, out_d, ret_d
        )
        sky_url = build_skyscanner_url(rq.origin, rq.destination, out_d, ret_d)
        trip_url = build_tripcom_url(rq.origin, rq.destination, out_d, ret_d)
        quote_rows.append(
            f"""
            <tr data-dest-row data-days="{days}" data-month="{esc(out_d[:7])}">
              <td class="tabular"><strong>{esc(out_d)}</strong> → {esc(ret_d)}</td>
              <td class="tabular">{days} 天</td>
              <td class="tabular"><strong>{esc(fmt_twd(p))}</strong></td>
              <td class="tabular"><span class="deal-badge {tier_cls}">{esc(tier_txt)}</span> <small>{diff_pct:+.1f}%</small></td>
              <td>{esc(airline_txt)} / {esc(stops_txt)}</td>
              <td class="table-actions">
                <a class="btn btn-primary btn-xs" href="{esc(q_url)}" target="_blank" rel="noopener noreferrer">Google Flights ↗</a>
                <a class="btn btn-partner btn-xs" data-affiliate-partner="skyscanner" href="{esc(sky_url)}" target="_blank" rel="sponsored noopener noreferrer">Skyscanner ↗</a>
                <a class="btn btn-partner btn-xs" data-affiliate-partner="tripcom" href="{esc(trip_url)}" target="_blank" rel="sponsored noopener noreferrer">Trip.com ↗</a>
              </td>
            </tr>
            """.strip()
        )

    monthly_rows = compute_monthly_summary(quotes, mean_price)
    cheapest_month = min(monthly_rows, key=lambda m: m["min_price"]) if monthly_rows else None
    monthly_cards = []
    for m in monthly_rows:
        is_best_m = cheapest_month and m["month"] == cheapest_month["month"]
        monthly_cards.append(
            f"""
            <div class="month-tile{" best-month" if is_best_m else ""}">
              <div class="month-name tabular">{esc(m["month"])}{" · 最便宜月份" if is_best_m else ""}</div>
              <strong class="tabular">{esc(fmt_twd(m["min_price"]))}</strong>
              <small class="tabular">月均 {esc(fmt_twd(m["avg_price"]))} · {m["count"]} 筆報價</small>
            </div>
            """.strip()
        )

    other_links = "".join(
        f"""
        <a class="related-pill" href="{root_prefix}{esc(other.slug)}/">
          <span>{esc(get_origin_meta(other.origin)["name_zh"][:2])}飛{esc(get_dest_meta(other.destination, other.name)["city_zh"])}</span>
          <strong class="tabular">{esc(fmt_twd((other.raw_route.get("best_quote") or {}).get("price")))}</strong>
        </a>
        """.strip()
        for other in qualifying
        if other.route_id != rq.route_id
    )

    page_title = f"{om['name_zh'][:2]}飛{dm['city_zh']}便宜機票 ({rq.origin} → {rq.destination}) — 歷史均價與低價買點 | {SITE_BRAND_ZH}"
    page_desc = (
        f"即時追蹤{om['name_zh']} ({rq.origin}) 飛往{dm['country_zh']}{dm['city_zh']} ({rq.destination}) 的 5–8 天來回機票。"
        f"目前最低 {fmt_twd(best_price)}、年均價 {fmt_twd(mean_price)}、破盤買點門檻 {fmt_twd(threshold_price)}（共 {rq.sample_count} 筆真實樣本）。"
    )
    canonical_tag = f'<link rel="canonical" href="{esc(base_url)}/{esc(rq.slug)}/" />' if base_url else ""
    og_url = f'<meta property="og:url" content="{esc(base_url)}/{esc(rq.slug)}/" />' if base_url else ""

    json_ld = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "WebPage",
            "name": page_title,
            "description": page_desc,
            "breadcrumb": {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "首頁", **({"item": f"{base_url}/"} if base_url else {})},
                    {"@type": "ListItem", "position": 2, "name": f"{om['name_zh'][:2]}飛{dm['city_zh']}便宜機票"},
                ],
            },
            "mainEntity": {
                "@type": "Offer",
                "name": f"{rq.origin} to {rq.destination} Round-Trip Economy Flight",
                "price": round(best_price),
                "priceCurrency": "TWD",
                "availability": "https://schema.org/InStock",
                "url": best_url,
            },
        },
        ensure_ascii=False,
    )

    return f"""<!DOCTYPE html>
<html lang="zh-Hant" data-theme="light">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc(page_title)}</title>
  <meta name="description" content="{esc(page_desc)}" />
  {canonical_tag}
  <meta property="og:type" content="article" />
  <meta property="og:title" content="{esc(page_title)}" />
  <meta property="og:description" content="{esc(page_desc)}" />
  {og_url}
  <link rel="icon" type="image/svg+xml" href="../favicon.svg" />
  <link rel="stylesheet" href="../site.css" />
  <script type="application/ld+json">{json_ld}</script>
</head>
<body data-page="destination" data-root="../" data-route-id="{esc(rq.route_id)}" data-destination="{esc(rq.destination)}">
  {render_header("../", "destinations", updated_label, is_demo)}

  <main class="container page-main">
    <nav class="breadcrumb" aria-label="麵包屑導覽">
      <a href="../">所有機票優惠</a>
      <span aria-hidden="true">/</span>
      <a href="../#destinations">熱門目的地</a>
      <span aria-hidden="true">/</span>
      <span>{esc(om["name_zh"][:2])}飛{esc(dm["city_zh"])} ({esc(rq.origin)} → {esc(rq.destination)})</span>
    </nav>

    <section class="hero-card dest-hero">
      <div class="hero-copy">
        <div class="deal-route-meta">
          <span class="route-pill tabular">{esc(rq.origin)} → {esc(rq.destination)}</span>
          <span class="region-pill">{esc(rq.region)}</span>
          <span class="fresh-badge live">真實追蹤 {rq.sample_count} 筆樣本</span>
        </div>
        <h1>{esc(om["name_zh"][:2])}飛{esc(dm["city_zh"])}便宜機票 ({esc(dm["city_en"])})</h1>
        <p class="hero-lead">
          追蹤 {esc(om["name_zh"])} ({esc(rq.origin)}) 往返 {esc(dm["country_zh"])} {esc(dm["airport_zh"])} ({esc(rq.destination)}) 之 5–8 天經濟艙來回票價。
          {f"目前以 <strong>{esc(cheapest_month['month'])}</strong> 最便宜（最低 {esc(fmt_twd(cheapest_month['min_price']))}）。" if cheapest_month else ""}
        </p>
        <div class="hero-cta">
          <a class="btn btn-primary btn-lg" href="{esc(best_url)}" target="_blank" rel="noopener noreferrer">查看最低價 {esc(fmt_twd(best_price))} ↗</a>
          <a class="btn btn-partner btn-lg" data-affiliate-partner="skyscanner" href="{esc(build_skyscanner_url(rq.origin, rq.destination, best_out, best_ret) if best_out and best_ret else 'https://www.skyscanner.com.tw/')}" target="_blank" rel="sponsored noopener noreferrer">Skyscanner 合作比價 ↗</a>
          <a class="btn btn-secondary btn-lg" href="#alerts">追蹤{esc(dm["city_zh"])}降價</a>
        </div>
      </div>

      <div class="hero-kpis tabular">
        <div class="kpi-tile">
          <span class="kpi-label">近期最低票價</span>
          <strong class="text-buy">{esc(fmt_twd(best_price))}</strong>
          <small>{esc(f"{best_out} → {best_ret} ({best_days}天)" if best_out else "資料更新中")}</small>
        </div>
        <div class="kpi-tile">
          <span class="kpi-label">歷史年均價 (Mean)</span>
          <strong>{esc(fmt_twd(mean_price))}</strong>
          <small>標準差 SD {esc(fmt_twd(sd_price))}</small>
        </div>
        <div class="kpi-tile">
          <span class="kpi-label">破盤買進下軌 (-2 SD)</span>
          <strong class="text-buy">{esc(fmt_twd(threshold_price))}</strong>
          <small>{esc(week_text)}</small>
        </div>
        <div class="kpi-tile">
          <span class="kpi-label">歷史價格區間</span>
          <strong>{esc(fmt_twd(stats.get("min_price")))}</strong>
          <small>最高 {esc(fmt_twd(stats.get("max_price")))} · {rq.history_days} 天紀錄</small>
        </div>
      </div>
    </section>

    {render_ad_slot("dest-top-leaderboard", "728×90 / 320×100", f"{dm['city_zh']}航線頁首廣告版位", "leaderboard")}

    {render_affiliate_disclosure("../")}

    <section class="section-card" aria-labelledby="cheapest-dates-title">
      <div class="section-head">
        <div>
          <span class="eyebrow">CHEAPEST ROUND-TRIP DATES</span>
          <h2 id="cheapest-dates-title">{esc(rq.origin)} → {esc(rq.destination)} 最新最便宜出發日期（前 {len(cheapest_quotes)} 筆）</h2>
          <p class="section-desc">以下日期均來自本專案真實追蹤之未來來回報價；可直接在瀏覽器依停留天數篩選。</p>
        </div>
        <div class="pill-row" id="dest-days-filter" role="group" aria-label="停留天數篩選">
          <button type="button" class="filter-pill active" data-dest-days="ALL">全部天數</button>
          <button type="button" class="filter-pill" data-dest-days="5">5 天</button>
          <button type="button" class="filter-pill" data-dest-days="6">6 天</button>
          <button type="button" class="filter-pill" data-dest-days="7">7 天</button>
          <button type="button" class="filter-pill" data-dest-days="8">8 天</button>
        </div>
      </div>

      <div class="table-wrap">
        <table class="deals-table">
          <thead>
            <tr>
              <th>出發 → 回程日期</th>
              <th>停留天數</th>
              <th>來回票價</th>
              <th>與年均價比較</th>
              <th>航空 / 轉機</th>
              <th>比價與訂票</th>
            </tr>
          </thead>
          <tbody id="dest-quotes-body">
            {"".join(quote_rows)}
          </tbody>
        </table>
      </div>
      <p id="dest-table-empty" class="empty-note hidden">此停留天數在前 {len(cheapest_quotes)} 筆最便宜清單中暫無符合項目，請切換其他天數或前往首頁篩選。</p>
    </section>

    <div class="two-col-grid">
      <section class="section-card" aria-labelledby="monthly-title">
        <div class="section-head">
          <div>
            <span class="eyebrow">MONTHLY PRICE GUIDE</span>
            <h2 id="monthly-title">各月份最低與平均票價（涵蓋 {rq.months_covered} 個月）</h2>
          </div>
        </div>
        <div class="month-grid">
          {"".join(monthly_cards)}
        </div>
      </section>

      <section class="section-card" aria-labelledby="trend-title">
        <div class="section-head">
          <div>
            <span class="eyebrow">DAILY TRACKING TREND</span>
            <h2 id="trend-title">近 {rq.history_days} 天採集價格走勢</h2>
            <p class="section-desc">綠線為每日掃描最低價，橘虛線為當日平均價，虛線底標為 -2 SD 破盤買點。</p>
          </div>
        </div>
        <div class="svg-wrap">
          {render_history_svg(history, mean_price, threshold_price)}
        </div>
        <div class="trend-foot">
          <a class="btn btn-secondary btn-sm" href="../terminal/">開啟互動布林通道看盤室 →</a>
        </div>
      </section>
    </div>

    {render_ad_slot("dest-mid-rectangle", "336×280 / Responsive", f"{dm['city_zh']}航線內文展示廣告版位", "infeed")}

    {render_alert_signup_section("../", qualifying, preselected_dest=rq.destination, heading=f"訂閱{om['name_zh'][:2]}飛{dm['city_zh']} ({rq.destination}) 降價提醒")}

    <section class="section-card" aria-labelledby="other-dest-title">
      <div class="section-head">
        <div>
          <span class="eyebrow">EXPLORE MORE ROUTES</span>
          <h2 id="other-dest-title">探索其他熱門便宜機票航線</h2>
        </div>
        <a class="btn btn-ghost btn-sm" href="../#deals">返回所有優惠清單 →</a>
      </div>
      <div class="related-grid">
        {other_links}
      </div>
    </section>
  </main>

  {render_footer("../", qualifying, updated_label)}
  <script src="../site-config.js"></script>
  <script src="../site.js"></script>
</body>
</html>
"""


def render_privacy_page(
    market: dict[str, Any],
    qualifying: list[RouteQualification],
    base_url: str,
) -> str:
    updated_label = fmt_date_short(str(market.get("generated_at", "")))
    is_demo = bool(market.get("is_demo", False))
    canonical_tag = f'<link rel="canonical" href="{esc(base_url)}/privacy/" />' if base_url else ""

    return f"""<!DOCTYPE html>
<html lang="zh-Hant" data-theme="light">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>隱私權聲明與聯盟行銷揭露 | {esc(SITE_BRAND_ZH)}</title>
  <meta name="description" content="{esc(SITE_BRAND_ZH)}的聯盟行銷揭露、廣告版位 Cookie 說明與降價提醒隱私權政策。" />
  {canonical_tag}
  <link rel="icon" type="image/svg+xml" href="../favicon.svg" />
  <link rel="stylesheet" href="../site.css" />
</head>
<body data-page="privacy" data-root="../">
  {render_header("../", "privacy", updated_label, is_demo)}

  <main class="container page-main prose-page">
    <nav class="breadcrumb" aria-label="麵包屑導覽">
      <a href="../">所有機票優惠</a>
      <span aria-hidden="true">/</span>
      <span>隱私權聲明與聯盟行銷揭露</span>
    </nav>

    <section class="section-card prose-card">
      <span class="eyebrow">TRANSPARENCY & PRIVACY</span>
      <h1>隱私權聲明與聯盟行銷揭露</h1>
      <p class="section-desc">最後更新：{esc(updated_label)}</p>

      {render_ad_slot("privacy-top-banner", "728×90 / 320×100", "頁首展示廣告版位", "leaderboard")}

      <h2 id="affiliate-disclosure">1. 聯盟行銷揭露（Affiliate Disclosure）</h2>
      <p>
        {esc(SITE_BRAND_ZH)}（{esc(SITE_BRAND_EN)}）為免費提供給旅客的機票價格監控網站。為支應網域、自動化排程與維運成本，本站頁面包含兩類商業元素：
      </p>
      <ul>
        <li><strong>合作比價與訂票聯盟連結</strong>（例如 Skyscanner、Trip.com 等，標示為「合作比價」並加上 <code>rel="sponsored"</code>）：當您透過此類連結前往合作平台並完成訂票時，本站可能會獲得合作夥伴支付的推薦佣金，<strong>您支付的票價不會因此增加</strong>。</li>
        <li><strong>展示型廣告版位</strong>：本站各頁面預留固定高度的展示型廣告版位（標示「廣告 · Ad」），正式上線後將接入第三方廣告聯播網。</li>
      </ul>
      <p>
        本站所有低價排行、歷史年均價與 <code>-2 SD</code> 買進訊號均由自動化程式依據歷史票價資料客觀計算，不受合作夥伴或廣告商影響。
      </p>

      <h2 id="privacy-policy">2. 隱私權與資料蒐集說明（Privacy Note）</h2>
      <ul>
        <li><strong>免帳號、免付費</strong>：本站目前不設會員登入系統，亦不蒐集任何信用卡或付款資訊。</li>
        <li><strong>降價提醒表單</strong>：僅在您主動送出降價提醒時，處理您填寫的 Email、偏好的出發機場（TPE / KHH / RMQ）、追蹤目的地與預算條件。在本機預覽／正式串接郵件服務前，表單資料僅儲存在您自己的瀏覽器 <code>localStorage</code>，不會傳送至第三方伺服器。</li>
        <li><strong>本機瀏覽偏好</strong>：本站使用瀏覽器 <code>localStorage</code> 記住深淺色主題切換與篩選偏好，您可隨時於瀏覽器設定清除。</li>
        <li><strong>第三方廣告與合作網站 Cookie</strong>：待正式上線啟用廣告聯播網或當您點擊前往 Google Flights、Skyscanner、Trip.com 等外部網站時，第三方平台可能依其隱私政策使用 Cookie 或追蹤參數。</li>
      </ul>

      <h2 id="data-accuracy">3. 票價資料來源與免責聲明</h2>
      <p>
        本站票價資料係依設定排程自動查詢公開航班搜尋結果並紀錄於歷史資料庫。機票價格變動迅速，且部分來源未提供航空公司或轉機次數資訊（本站皆如實標示為「未提供」），實際價格、稅費與行李規定請以最終購票網站結帳頁面為準。
      </p>

      <div class="prose-actions">
        <a class="btn btn-primary" href="../#deals">返回瀏覽所有優惠</a>
        <a class="btn btn-secondary" href="../#alerts">管理降價提醒</a>
      </div>
    </section>
  </main>

  {render_footer("../", qualifying, updated_label)}
  <script src="../site-config.js"></script>
  <script src="../site.js"></script>
</body>
</html>
"""


def build_terminal_page(
    output_dir: Path,
    template_source: Path,
    updated_label: str,
) -> Path:
    """Build docs/terminal/index.html preserving the interactive Bollinger terminal with ad slot & disclosures."""
    terminal_dir = output_dir / "terminal"
    terminal_dir.mkdir(parents=True, exist_ok=True)
    terminal_html = template_source.read_text(encoding="utf-8")

    # Adjust relative asset paths for /terminal/
    terminal_html = terminal_html.replace(
        '<link rel="stylesheet" href="./styles.css" />',
        '<link rel="icon" type="image/svg+xml" href="../favicon.svg" />\n  <link rel="stylesheet" href="../styles.css" />',
    )
    terminal_html = terminal_html.replace('src="./app.js"', 'src="../app.js"')
    terminal_html = terminal_html.replace(
        "<body>",
        '<body data-market-url="../data/market.json">',
        1,
    )

    # Inject a slim public-site navigation & disclosure strip + ad slot + footer privacy note
    top_strip = (
        '<div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px 16px;'
        'padding:8px 20px;background:var(--surface-elevated);border-bottom:1px solid var(--border);font-size:12px;">'
        '<div><a href="../" style="color:var(--accent);font-weight:700;text-decoration:none;">← 返回公開優惠首頁（所有優惠與熱門航線）</a>'
        ' · <a href="../privacy/" style="color:var(--muted);text-decoration:underline;">聯盟行銷揭露與隱私權聲明</a></div>'
        '<div style="color:var(--muted);">進階布林通道看盤室 · 聯盟連結與廣告版位揭露適用全站規範</div>'
        '</div>'
    )
    ad_and_disclosure_footer = f"""
  <section style="max-width:1520px;margin:0 auto 24px;padding:0 20px;">
    <div class="panel" style="padding:14px 16px;margin-bottom:12px;text-align:center;border-style:dashed;" data-ad-slot="terminal-banner" data-ad-format="auto" aria-label="廣告版位">
      <span style="display:inline-block;padding:2px 7px;border-radius:4px;background:var(--accent-soft);color:var(--accent);font-size:11px;font-weight:700;margin-right:8px;">廣告 · Ad</span>
      <span class="muted">看盤室底部展示廣告版位（728×90 / 320×100）— 預留給廣告聯播網，上線後啟用</span>
    </div>
    <footer class="panel" style="padding:14px 16px;font-size:12px;color:var(--muted);line-height:1.6;">
      <p style="margin:0 0 6px;"><strong>聯盟行銷揭露：</strong>本站部分外部訂票與比價連結可能為聯盟行銷連結，透過連結購票不會增加您的費用；所有低價買點皆依歷史票價統計自動計算。</p>
      <p style="margin:0;"><strong>隱私權聲明：</strong>看盤室設定與自選航線僅儲存於您的瀏覽器本機 <code>localStorage</code>。更新時間：{esc(updated_label)} · <a href="../privacy/" style="color:var(--accent);">查看完整隱私與聯盟揭露</a></p>
    </footer>
  </section>
    """.strip()

    terminal_html = terminal_html.replace('<header class="topbar">', f"{top_strip}\n  <header class=\"topbar\">", 1)
    terminal_html = terminal_html.replace('<script src="../app.js"></script>', f"{ad_and_disclosure_footer}\n  <script src=\"../app.js\"></script>", 1)

    target = terminal_dir / "index.html"
    target.write_text(terminal_html, encoding="utf-8")
    return target


def write_seo_files(
    output_dir: Path,
    qualifying: list[RouteQualification],
    base_url: str,
) -> None:
    clean_base = base_url.rstrip("/")
    urls = ["/", "/terminal/", "/privacy/"] + [f"/{rq.slug}/" for rq in qualifying]
    if clean_base:
        loc_entries = "\n".join(
            f"  <url><loc>{esc(clean_base + path)}</loc></url>" for path in urls
        )
    else:
        loc_entries = "\n".join(
            f"  <url><loc>{esc(path)}</loc></url>" for path in urls
        )
    sitemap = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{loc_entries}\n"
        "</urlset>\n"
    )
    (output_dir / "sitemap.xml").write_text(sitemap, encoding="utf-8")

    robots_lines = [
        "User-agent: *",
        "Allow: /",
    ]
    if clean_base:
        robots_lines.append(f"Sitemap: {clean_base}/sitemap.xml")
    (output_dir / "robots.txt").write_text("\n".join(robots_lines) + "\n", encoding="utf-8")


def infer_base_url(market: dict[str, Any], override: str = "") -> str:
    if override.strip():
        return override.strip().rstrip("/")
    repo = str((market.get("config") or {}).get("repo") or "").strip()
    if "/" in repo:
        owner, name = repo.split("/", 1)
        if owner and name:
            return f"https://{owner}.github.io/{name}"
    return ""


def build_site(
    market_data_path: Path = Path("docs/data/market.json"),
    output_dir: Path = Path("docs"),
    base_url: str = "",
    terminal_template: Path | None = None,
) -> dict[str, Any]:
    """Generate the full static flight deal website from real market.json data."""
    if not market_data_path.is_file():
        raise FileNotFoundError(f"Market data file not found: {market_data_path}")

    market = json.loads(market_data_path.read_text(encoding="utf-8"))
    qualifying, excluded = evaluate_routes(market)
    shared_deals = build_shared_deals(qualifying)
    resolved_base_url = infer_base_url(market, base_url)
    updated_label = fmt_date_short(str(market.get("generated_at", "")))

    output_dir.mkdir(parents=True, exist_ok=True)
    data_dir = output_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    # Preserve terminal template before replacing docs/index.html if needed
    tpl_path = terminal_template or (output_dir / "terminal" / "template.html")
    if not tpl_path.is_file():
        existing_index = output_dir / "index.html"
        if existing_index.is_file() and "bollinger-chart" in existing_index.read_text(encoding="utf-8"):
            tpl_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(existing_index, tpl_path)

    # Write shared browser deals catalog
    deals_payload = {
        "schema_version": 1,
        "generated_at": market.get("generated_at", ""),
        "provider": market.get("provider", ""),
        "is_demo": bool(market.get("is_demo", False)),
        "origins": [
            {
                **orig,
                "deal_count": sum(1 for d in shared_deals if d["origin"] == orig["code"]),
                "has_data": any(d["origin"] == orig["code"] for d in shared_deals),
            }
            for orig in REQUIRED_ORIGINS
        ],
        "destinations": [
            {
                "route_id": rq.route_id,
                "origin": rq.origin,
                "destination": rq.destination,
                "name": rq.name,
                "city_zh": get_dest_meta(rq.destination, rq.name)["city_zh"],
                "city_en": get_dest_meta(rq.destination, rq.name)["city_en"],
                "region": rq.region,
                "slug": rq.slug,
                "sample_count": rq.sample_count,
                "quote_count": rq.quote_count,
                "history_days": rq.history_days,
                "months_covered": rq.months_covered,
                "qualifies": True,
                "reason": rq.reason,
            }
            for rq in qualifying
        ]
        + [
            {
                "route_id": ex.route_id,
                "origin": ex.origin,
                "destination": ex.destination,
                "name": ex.name,
                "city_zh": get_dest_meta(ex.destination, ex.name)["city_zh"],
                "city_en": get_dest_meta(ex.destination, ex.name)["city_en"],
                "region": ex.region,
                "slug": ex.slug,
                "sample_count": ex.sample_count,
                "quote_count": ex.quote_count,
                "history_days": ex.history_days,
                "months_covered": ex.months_covered,
                "qualifies": False,
                "reason": ex.reason,
            }
            for ex in excluded
        ],
        "deals": shared_deals,
    }
    (data_dir / "deals.json").write_text(
        json.dumps(deals_payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )

    # Render homepage
    homepage_html = render_homepage(market, qualifying, excluded, shared_deals, resolved_base_url)
    (output_dir / "index.html").write_text(homepage_html, encoding="utf-8")

    # Render each qualifying destination SEO page
    generated_pages: list[str] = ["/", "/privacy/"]
    for rq in qualifying:
        dest_dir = output_dir / rq.slug
        dest_dir.mkdir(parents=True, exist_ok=True)
        page_html = render_destination_page(rq, market, qualifying, resolved_base_url)
        (dest_dir / "index.html").write_text(page_html, encoding="utf-8")
        generated_pages.append(f"/{rq.slug}/")

    # Render privacy & disclosure page
    privacy_dir = output_dir / "privacy"
    privacy_dir.mkdir(parents=True, exist_ok=True)
    (privacy_dir / "index.html").write_text(
        render_privacy_page(market, qualifying, resolved_base_url),
        encoding="utf-8",
    )

    # Render preserved Bollinger terminal page
    if tpl_path.is_file():
        build_terminal_page(output_dir, tpl_path, updated_label)
        generated_pages.append("/terminal/")

    write_seo_files(output_dir, qualifying, resolved_base_url)

    return {
        "output_dir": str(output_dir),
        "base_url": resolved_base_url,
        "qualifying": [
            {
                "route_id": rq.route_id,
                "slug": rq.slug,
                "name": rq.name,
                "sample_count": rq.sample_count,
                "quote_count": rq.quote_count,
                "history_days": rq.history_days,
                "months_covered": rq.months_covered,
                "reason": rq.reason,
            }
            for rq in qualifying
        ],
        "excluded": [
            {
                "route_id": ex.route_id,
                "name": ex.name,
                "sample_count": ex.sample_count,
                "reason": ex.reason,
            }
            for ex in excluded
        ],
        "deals_count": len(shared_deals),
        "pages": generated_pages,
    }


class CleanUrlStaticHandler(SimpleHTTPRequestHandler):
    """Serve clean extensionless URLs (e.g. /taipei-to-tokyo-cheap-flights -> index.html) with HTTP 200."""

    def translate_path(self, path: str) -> str:
        translated = super().translate_path(path)
        p = Path(translated)
        if p.is_dir() and (p / "index.html").is_file():
            return str(p / "index.html")
        return translated

    def send_head(self):  # type: ignore[override]
        # Avoid 301 redirect when requesting /taipei-to-tokyo-cheap-flights without trailing slash
        path = self.translate_path(self.path)
        if Path(path).is_file():
            return super().send_head()
        return super().send_head()


def serve_local_preview(output_dir: Path, host: str = "127.0.0.1", port: int = 8000) -> None:
    handler = partial(CleanUrlStaticHandler, directory=str(output_dir.resolve()))
    server = ThreadingHTTPServer((host, port), handler)
    print(f"Serving static flight deal site from {output_dir.resolve()} at http://{host}:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping local preview server.")
    finally:
        server.server_close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build and preview the static flight deal website.")
    parser.add_argument("--market-data", default="docs/data/market.json", help="Path to market.json")
    parser.add_argument("--output-dir", default="docs", help="Output directory for static site")
    parser.add_argument("--base-url", default="", help="Optional canonical site base URL")
    parser.add_argument("--serve", action="store_true", help="Start a local preview HTTP server after building")
    parser.add_argument("--host", default="127.0.0.1", help="Preview server host")
    parser.add_argument("--port", type=int, default=8000, help="Preview server port")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = build_site(
        market_data_path=Path(args.market_data),
        output_dir=Path(args.output_dir),
        base_url=args.base_url,
    )
    print(
        f"Built static deal site into {report['output_dir']}: "
        f"{len(report['qualifying'])} destination pages, "
        f"{len(report['excluded'])} excluded, "
        f"{report['deals_count']} shared deals."
    )
    if args.serve:
        serve_local_preview(Path(args.output_dir), host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
