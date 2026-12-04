"""Discord Webhook notifier with rich Traditional Chinese embeds and rate-limit retry."""

from __future__ import annotations

from datetime import datetime
import json
import logging
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from src.models import DealAlert, RouteStats

logger = logging.getLogger(__name__)

DISCORD_MAX_EMBEDS_PER_MSG = 10
DISCORD_SAFE_CHAR_BUDGET = 5500


class NotificationError(RuntimeError):
    """Raised when sending a Discord Webhook message fails."""


def _fmt_price(amount: float, currency: str = "TWD") -> str:
    if currency == "TWD":
        return f"NT$ {amount:,.0f}"
    return f"{currency} {amount:,.0f}"


def _embed_char_size(embed: dict[str, Any]) -> int:
    total = len(embed.get("title", "")) + len(embed.get("description", ""))
    footer = embed.get("footer", {})
    total += len(footer.get("text", ""))
    for f in embed.get("fields", []):
        total += len(f.get("name", "")) + len(f.get("value", ""))
    return total


def _chunk_embeds(embeds: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    batches: list[list[dict[str, Any]]] = []
    cur_batch: list[dict[str, Any]] = []
    cur_chars = 0

    for embed in embeds:
        size = _embed_char_size(embed)
        if cur_batch and (
            len(cur_batch) >= DISCORD_MAX_EMBEDS_PER_MSG
            or cur_chars + size > DISCORD_SAFE_CHAR_BUDGET
        ):
            batches.append(cur_batch)
            cur_batch = []
            cur_chars = 0
        cur_batch.append(embed)
        cur_chars += size

    if cur_batch:
        batches.append(cur_batch)
    return batches


class DiscordNotifier:
    """Sends deal alerts, weekly summaries, and error notices via Discord Webhook."""

    def __init__(self, webhook_url: str, timeout: float = 20.0, max_retries: int = 3) -> None:
        self.webhook_url = webhook_url.strip()
        self.timeout = timeout
        self.max_retries = max_retries

    def _post_payload(self, payload: dict[str, Any]) -> None:
        if not self.webhook_url:
            raise NotificationError("DISCORD_WEBHOOK_URL is not configured")

        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "FlightDealTracker/1.0",
        }
        last_error: Exception | None = None

        for attempt in range(self.max_retries):
            req = Request(self.webhook_url, data=data, headers=headers, method="POST")
            try:
                with urlopen(req, timeout=self.timeout) as resp:
                    if 200 <= resp.status < 300:
                        return
            except HTTPError as exc:
                status = exc.code
                body = ""
                try:
                    body = exc.read().decode("utf-8", errors="replace")[:300]
                except Exception:
                    pass
                if status == 429 and attempt + 1 < self.max_retries:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    try:
                        delay = float(retry_after) if retry_after else 2.0
                    except ValueError:
                        delay = 2.0
                    time.sleep(min(max(delay, 0.5), 30.0))
                    last_error = exc
                    continue
                if status in (500, 502, 503, 504) and attempt + 1 < self.max_retries:
                    time.sleep(2.0**attempt)
                    last_error = exc
                    continue
                raise NotificationError(f"Discord webhook HTTP {status}: {body or exc.reason}") from exc
            except URLError as exc:
                last_error = exc
                if attempt + 1 < self.max_retries:
                    time.sleep(2.0**attempt)
                    continue
                raise NotificationError(f"Discord webhook network error: {exc.reason}") from exc

        raise NotificationError(f"Discord webhook failed after retries: {last_error}")

    def send_embeds(self, embeds: list[dict[str, Any]], content: str | None = None) -> None:
        batches = _chunk_embeds(embeds)
        for idx, batch in enumerate(batches):
            payload: dict[str, Any] = {
                "username": "機票低價雷達",
                "embeds": batch,
            }
            if idx == 0 and content:
                payload["content"] = content
            self._post_payload(payload)
            if idx + 1 < len(batches):
                time.sleep(0.5)

    @staticmethod
    def build_deal_embeds(deals: list[DealAlert], generated_at: datetime | None = None) -> list[dict[str, Any]]:
        ts = (generated_at or datetime.now()).strftime("%Y-%m-%d %H:%M")
        embeds: list[dict[str, Any]] = []

        for deal in deals:
            q = deal.quote
            s = deal.stats
            color = 0xFF4500 if deal.z_score <= -2.5 else 0x00D26A
            prefix = "📉 票價再下殺！" if deal.is_price_drop_update else "🔥 發現超低價機票！"
            title = f"{prefix} {q.origin} ⇄ {q.destination} {s.destination_name}"

            extra_parts: list[str] = []
            if q.airline:
                extra_parts.append(f"航空：`{q.airline}`")
            if q.stops is not None:
                stop_label = "直飛" if q.stops == 0 else f"轉機 {q.stops} 次"
                extra_parts.append(f"轉機：{stop_label}")
            extra_parts.append(f"來源：`{q.provider}`")

            fields = [
                {
                    "name": "📅 出發／回程日期",
                    "value": f"`{q.outbound_date}` → `{q.return_date}`（共 **{q.trip_days}** 天）",
                    "inline": False,
                },
                {
                    "name": "💰 目前票價",
                    "value": f"**{_fmt_price(q.price, q.currency)}**",
                    "inline": True,
                },
                {
                    "name": "📊 年均價 (Mean)",
                    "value": _fmt_price(s.mean_price, s.currency),
                    "inline": True,
                },
                {
                    "name": "🎯 警報門檻 (-2 SD)",
                    "value": _fmt_price(s.threshold_price, s.currency),
                    "inline": True,
                },
                {
                    "name": "📉 省下金額／偏離度",
                    "value": (
                        f"省 **{_fmt_price(deal.discount_amount, q.currency)}**"
                        f"（**-{deal.discount_pct:.1f}%** / **{deal.z_score:.2f} SD**）"
                    ),
                    "inline": False,
                },
            ]
            if q.booking_url:
                fields.append(
                    {
                        "name": "🔗 立即查票",
                        "value": f"[在 Google Flights 查看該日期組合]({q.booking_url})",
                        "inline": False,
                    }
                )

            embeds.append(
                {
                    "title": title,
                    "color": color,
                    "description": " ｜ ".join(extra_parts),
                    "fields": fields,
                    "footer": {"text": f"樣本數：{s.sample_count} 筆 ｜ 標準差 SD：{_fmt_price(s.sd_price, s.currency)} ｜ {ts}"},
                }
            )

        return embeds

    def send_deal_alerts(self, deals: list[DealAlert], generated_at: datetime | None = None) -> None:
        if not deals:
            return
        embeds = self.build_deal_embeds(deals, generated_at=generated_at)
        self.send_embeds(embeds, content=f"🚨 **偵測到 {len(deals)} 筆低於年均價 2 個標準差的超值機票！**")

    @staticmethod
    def _trend_label(stats: RouteStats) -> str:
        if stats.best_quote is None or stats.week_ago_min_price is None or stats.week_ago_min_price <= 0:
            return "🆕 累積基準中"
        cur = stats.best_quote.price
        prev = stats.week_ago_min_price
        diff_pct = (cur - prev) / prev * 100.0
        if diff_pct <= -3.0:
            return f"↘️ 比上週低 {abs(diff_pct):.1f}%"
        if diff_pct >= 3.0:
            return f"↗️ 比上週高 {diff_pct:.1f}%"
        return f"➡️ 與上週持平 ({diff_pct:+.1f}%)"

    @classmethod
    def build_weekly_summary_embeds(
        cls,
        route_stats_list: list[RouteStats],
        health: dict[str, int],
        provider_name: str,
        min_samples: int,
        generated_at: datetime | None = None,
    ) -> list[dict[str, Any]]:
        ts = (generated_at or datetime.now()).strftime("%Y-%m-%d %H:%M")
        fields: list[dict[str, Any]] = []

        for stats in route_stats_list:
            if stats.sample_count == 0:
                value = "尚無有效票價樣本（待後續排程累積）"
            else:
                trend = cls._trend_label(stats)
                ready_tag = "✅ 監控中" if stats.sample_count >= min_samples else f"⏳ 暖機中 ({stats.sample_count}/{min_samples})"
                lines = [
                    f"年均價：**{_fmt_price(stats.mean_price, stats.currency)}** ± {_fmt_price(stats.sd_price, stats.currency)}（{stats.sample_count} 筆）",
                    f"-2 SD 門檻：**{_fmt_price(stats.threshold_price, stats.currency)}** ｜ {ready_tag}",
                ]
                if stats.best_quote is not None:
                    bq = stats.best_quote
                    best_str = f"**{_fmt_price(bq.price, bq.currency)}**（`{bq.outbound_date}` → `{bq.return_date}`, {bq.trip_days} 天）"
                    if bq.booking_url:
                        best_str += f" [查票]({bq.booking_url})"
                    lines.append(f"近期最低：{best_str}")
                lines.append(f"週趨勢：{trend}")
                value = "\n".join(lines)

            fields.append(
                {
                    "name": f"✈️ {stats.origin} ⇄ {stats.destination} {stats.destination_name}",
                    "value": value,
                    "inline": False,
                }
            )

        total_runs = health.get("total_runs", 0)
        ok_runs = health.get("ok_runs", 0)
        partial_runs = health.get("partial_runs", 0)
        failed_runs = health.get("failed_runs", 0)
        total_quotes = health.get("total_quotes", 0)
        total_deals = health.get("total_deals", 0)

        embeds: list[dict[str, Any]] = []
        chunk_size = 8
        field_chunks = [fields[i : i + chunk_size] for i in range(0, len(fields), chunk_size)] or [[]]

        for idx, chunk in enumerate(field_chunks):
            title = (
                "📊 每週機票價格趨勢摘要（心跳回報）"
                if idx == 0
                else f"📊 每週機票價格趨勢摘要（續 {idx + 1}/{len(field_chunks)}）"
            )
            embed: dict[str, Any] = {
                "title": title,
                "color": 0x5865F2,
                "fields": chunk,
                "footer": {"text": f"資料來源：{provider_name} ｜ 更新時間：{ts}"},
            }
            if idx == 0:
                embed["description"] = (
                    f"過去 7 天執行 **{total_runs}** 次"
                    f"（成功 {ok_runs} / 部分成功 {partial_runs} / 失敗 {failed_runs}），"
                    f"累積新報價 **{total_quotes}** 筆、觸發低價警報 **{total_deals}** 次。"
                )
            embeds.append(embed)

        return embeds

    def send_weekly_summary(
        self,
        route_stats_list: list[RouteStats],
        health: dict[str, int],
        provider_name: str,
        min_samples: int,
        generated_at: datetime | None = None,
    ) -> None:
        embeds = self.build_weekly_summary_embeds(
            route_stats_list=route_stats_list,
            health=health,
            provider_name=provider_name,
            min_samples=min_samples,
            generated_at=generated_at,
        )
        self.send_embeds(embeds)

    def send_error_alert(
        self,
        summary_msg: str,
        details: str,
        provider_name: str,
        generated_at: datetime | None = None,
    ) -> None:
        ts = (generated_at or datetime.now()).strftime("%Y-%m-%d %H:%M")
        embed = {
            "title": "⚠️ 機票追蹤器執行異常通知",
            "color": 0xFFA500,
            "description": summary_msg,
            "fields": [
                {
                    "name": "目前資料來源",
                    "value": f"`{provider_name}`",
                    "inline": True,
                },
                {
                    "name": "錯誤細節",
                    "value": f"```{details[:900]}```",
                    "inline": False,
                },
                {
                    "name": "💡 快速切換備援來源",
                    "value": (
                        "若免費來源連續遭限流，可到 GitHub Repository：\n"
                        "`Settings → Secrets and variables → Actions → Variables` 新增 `FLIGHT_PROVIDER`（如 `serpapi` 或 `searchapi`），並在 `Secrets` 填入對應 API Key 即可無痛切換。"
                    ),
                    "inline": False,
                },
            ],
            "footer": {"text": f"檢查時間：{ts}"},
        }
        self.send_embeds([embed])

    def send_test_message(self, provider_name: str, routes_count: int) -> None:
        embed = {
            "title": "✅ 機票低價追蹤器連線測試成功",
            "color": 0x00D26A,
            "description": (
                f"Discord Webhook 運作正常！\n"
                f"目前設定資料來源：`{provider_name}`，追蹤路線數量：**{routes_count}** 條。"
            ),
            "footer": {"text": "Flight Deal Tracker • Ready"},
        }
        self.send_embeds([embed])
