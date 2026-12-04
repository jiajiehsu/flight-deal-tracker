"""SQLite persistence for historical fares, alert cooldowns, run logs, and KV state."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from typing import Any

from src.models import FareQuote


class PriceStorage:
    """Manages SQLite storage for flight fare history and notifications."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "PriceStorage":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            PRAGMA journal_mode = DELETE;

            CREATE TABLE IF NOT EXISTS price_observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                route_id TEXT NOT NULL,
                origin TEXT NOT NULL,
                destination TEXT NOT NULL,
                outbound_date TEXT NOT NULL,
                return_date TEXT NOT NULL,
                trip_days INTEGER NOT NULL,
                price REAL NOT NULL,
                currency TEXT NOT NULL,
                airline TEXT NOT NULL DEFAULT '',
                stops INTEGER,
                booking_url TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL,
                scrape_date TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                UNIQUE(route_id, outbound_date, return_date, scrape_date)
            );

            CREATE INDEX IF NOT EXISTS idx_obs_route_scrape_out
                ON price_observations(route_id, scrape_date, outbound_date);

            CREATE TABLE IF NOT EXISTS alerts_sent (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                route_id TEXT NOT NULL,
                outbound_date TEXT NOT NULL,
                return_date TEXT NOT NULL,
                alerted_price REAL NOT NULL,
                threshold_price REAL NOT NULL,
                mean_price REAL NOT NULL,
                sd_price REAL NOT NULL,
                z_score REAL NOT NULL,
                sent_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_alerts_lookup
                ON alerts_sent(route_id, outbound_date, return_date, sent_at);

            CREATE TABLE IF NOT EXISTS run_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                provider TEXT NOT NULL,
                quotes_saved INTEGER NOT NULL,
                deals_found INTEGER NOT NULL,
                status TEXT NOT NULL,
                error_message TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS kv_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    def save_quotes(self, quotes: list[FareQuote], scrape_date: str) -> int:
        if not quotes:
            return 0
        rows = [
            (
                q.route_id,
                q.origin,
                q.destination,
                q.outbound_date,
                q.return_date,
                q.trip_days,
                q.price,
                q.currency,
                q.airline,
                q.stops,
                q.booking_url,
                q.provider,
                scrape_date,
                q.fetched_at,
            )
            for q in quotes
        ]
        self._conn.executemany(
            """
            INSERT INTO price_observations (
                route_id, origin, destination, outbound_date, return_date,
                trip_days, price, currency, airline, stops, booking_url,
                provider, scrape_date, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(route_id, outbound_date, return_date, scrape_date) DO UPDATE SET
                price = CASE
                    WHEN excluded.price < price_observations.price THEN excluded.price
                    ELSE price_observations.price
                END,
                airline = CASE
                    WHEN excluded.price < price_observations.price AND excluded.airline != ''
                    THEN excluded.airline
                    ELSE price_observations.airline
                END,
                stops = CASE
                    WHEN excluded.price < price_observations.price AND excluded.stops IS NOT NULL
                    THEN excluded.stops
                    ELSE price_observations.stops
                END,
                booking_url = CASE
                    WHEN excluded.price < price_observations.price AND excluded.booking_url != ''
                    THEN excluded.booking_url
                    ELSE price_observations.booking_url
                END,
                provider = CASE
                    WHEN excluded.price <= price_observations.price THEN excluded.provider
                    ELSE price_observations.provider
                END,
                fetched_at = excluded.fetched_at
            """,
            rows,
        )
        self._conn.commit()
        return len(rows)

    def get_route_price_history(
        self,
        route_id: str,
        window_days: int,
        today: date,
    ) -> list[float]:
        min_scrape_date = (today - timedelta(days=window_days)).isoformat()
        today_str = today.isoformat()
        cur = self._conn.execute(
            """
            SELECT price
            FROM price_observations
            WHERE route_id = ?
              AND scrape_date >= ?
              AND outbound_date >= ?
            ORDER BY scrape_date ASC, outbound_date ASC
            """,
            (route_id, min_scrape_date, today_str),
        )
        return [float(row["price"]) for row in cur.fetchall()]

    def get_route_observation_count(
        self,
        route_id: str,
        window_days: int,
        today: date,
    ) -> int:
        min_scrape_date = (today - timedelta(days=window_days)).isoformat()
        today_str = today.isoformat()
        cur = self._conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM price_observations
            WHERE route_id = ?
              AND scrape_date >= ?
              AND outbound_date >= ?
            """,
            (route_id, min_scrape_date, today_str),
        )
        row = cur.fetchone()
        return int(row["cnt"]) if row else 0

    def get_latest_best_quote(
        self,
        route_id: str,
        today: date,
        recent_days: int = 7,
    ) -> FareQuote | None:
        today_str = today.isoformat()
        recent_cutoff = (today - timedelta(days=recent_days)).isoformat()

        row = self._conn.execute(
            """
            SELECT p.*
            FROM price_observations p
            INNER JOIN (
                SELECT outbound_date, return_date, MAX(scrape_date) AS max_scrape
                FROM price_observations
                WHERE route_id = ?
                  AND scrape_date >= ?
                  AND outbound_date >= ?
                GROUP BY outbound_date, return_date
            ) latest
              ON p.outbound_date = latest.outbound_date
             AND p.return_date = latest.return_date
             AND p.scrape_date = latest.max_scrape
            WHERE p.route_id = ?
            ORDER BY p.price ASC, p.outbound_date ASC
            LIMIT 1
            """,
            (route_id, recent_cutoff, today_str, route_id),
        ).fetchone()

        if row is None:
            row = self._conn.execute(
                """
                SELECT *
                FROM price_observations
                WHERE route_id = ?
                  AND outbound_date >= ?
                ORDER BY price ASC, scrape_date DESC
                LIMIT 1
                """,
                (route_id, today_str),
            ).fetchone()

        if row is None:
            return None

        return FareQuote(
            route_id=row["route_id"],
            origin=row["origin"],
            destination=row["destination"],
            outbound_date=row["outbound_date"],
            return_date=row["return_date"],
            trip_days=int(row["trip_days"]),
            price=float(row["price"]),
            currency=row["currency"],
            provider=row["provider"],
            fetched_at=row["fetched_at"],
            airline=row["airline"] or "",
            stops=row["stops"],
            booking_url=row["booking_url"] or "",
        )

    def get_week_ago_min_price(self, route_id: str, today: date) -> float | None:
        start_str = (today - timedelta(days=14)).isoformat()
        end_str = (today - timedelta(days=6)).isoformat()
        today_str = today.isoformat()
        row = self._conn.execute(
            """
            SELECT MIN(price) AS min_price
            FROM price_observations
            WHERE route_id = ?
              AND scrape_date BETWEEN ? AND ?
              AND outbound_date >= ?
            """,
            (route_id, start_str, end_str, today_str),
        ).fetchone()
        if row and row["min_price"] is not None:
            return float(row["min_price"])
        return None

    def should_send_alert(
        self,
        route_id: str,
        outbound_date: str,
        return_date: str,
        price: float,
        cooldown_hours: int,
        re_alert_drop_pct: float,
        now: datetime,
    ) -> tuple[bool, bool]:
        """Return (should_send, is_price_drop_update)."""
        row = self._conn.execute(
            """
            SELECT alerted_price, sent_at
            FROM alerts_sent
            WHERE route_id = ?
              AND outbound_date = ?
              AND return_date = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (route_id, outbound_date, return_date),
        ).fetchone()

        if row is None:
            return True, False

        last_price = float(row["alerted_price"])
        last_sent = datetime.fromisoformat(row["sent_at"])
        if last_sent.tzinfo is None:
            last_sent = last_sent.replace(tzinfo=timezone.utc)
        now_aware = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)

        if now_aware - last_sent >= timedelta(hours=cooldown_hours):
            return True, False

        if re_alert_drop_pct > 0 and last_price > 0:
            drop_threshold = last_price * (1.0 - re_alert_drop_pct / 100.0)
            if price <= drop_threshold:
                return True, True

        return False, False

    def record_alert_sent(
        self,
        route_id: str,
        outbound_date: str,
        return_date: str,
        alerted_price: float,
        threshold_price: float,
        mean_price: float,
        sd_price: float,
        z_score: float,
        sent_at: datetime,
    ) -> None:
        sent_iso = sent_at.isoformat()
        self._conn.execute(
            """
            INSERT INTO alerts_sent (
                route_id, outbound_date, return_date, alerted_price,
                threshold_price, mean_price, sd_price, z_score, sent_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                route_id,
                outbound_date,
                return_date,
                alerted_price,
                threshold_price,
                mean_price,
                sd_price,
                z_score,
                sent_iso,
            ),
        )
        self._conn.commit()

    def prune_old_observations(self, retention_days: int, today: date) -> int:
        cutoff = (today - timedelta(days=retention_days)).isoformat()
        cur = self._conn.execute(
            "DELETE FROM price_observations WHERE scrape_date < ?",
            (cutoff,),
        )
        self._conn.commit()
        return cur.rowcount

    def record_run_log(
        self,
        started_at: datetime,
        finished_at: datetime,
        provider: str,
        quotes_saved: int,
        deals_found: int,
        status: str,
        error_message: str = "",
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO run_logs (
                started_at, finished_at, provider, quotes_saved,
                deals_found, status, error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                started_at.isoformat(),
                finished_at.isoformat(),
                provider,
                quotes_saved,
                deals_found,
                status,
                error_message[:1000],
            ),
        )
        self._conn.commit()

    def get_weekly_run_health(self, days: int = 7, now: datetime | None = None) -> dict[str, int]:
        ref = now or datetime.now(timezone.utc)
        cutoff = (ref - timedelta(days=days)).isoformat()
        rows = self._conn.execute(
            """
            SELECT status, quotes_saved, deals_found
            FROM run_logs
            WHERE started_at >= ?
            """,
            (cutoff,),
        ).fetchall()

        health = {
            "total_runs": len(rows),
            "ok_runs": 0,
            "partial_runs": 0,
            "failed_runs": 0,
            "total_quotes": 0,
            "total_deals": 0,
        }
        for row in rows:
            status = row["status"]
            if status == "ok":
                health["ok_runs"] += 1
            elif status == "partial":
                health["partial_runs"] += 1
            else:
                health["failed_runs"] += 1
            health["total_quotes"] += int(row["quotes_saved"])
            health["total_deals"] += int(row["deals_found"])
        return health

    def get_latest_route_quotes(
        self,
        route_id: str,
        today: date,
        window_days: int = 365,
    ) -> list[FareQuote]:
        """Return latest scrape observation per future (outbound_date, return_date) pair."""
        today_str = today.isoformat()
        cutoff_str = (today - timedelta(days=window_days)).isoformat()
        rows = self._conn.execute(
            """
            SELECT p.*
            FROM price_observations p
            INNER JOIN (
                SELECT outbound_date, return_date, MAX(scrape_date) AS max_scrape
                FROM price_observations
                WHERE route_id = ?
                  AND scrape_date >= ?
                  AND outbound_date >= ?
                GROUP BY outbound_date, return_date
            ) latest
              ON p.outbound_date = latest.outbound_date
             AND p.return_date = latest.return_date
             AND p.scrape_date = latest.max_scrape
            WHERE p.route_id = ?
            ORDER BY p.outbound_date ASC, p.trip_days ASC
            """,
            (route_id, cutoff_str, today_str, route_id),
        ).fetchall()

        return [
            FareQuote(
                route_id=row["route_id"],
                origin=row["origin"],
                destination=row["destination"],
                outbound_date=row["outbound_date"],
                return_date=row["return_date"],
                trip_days=int(row["trip_days"]),
                price=float(row["price"]),
                currency=row["currency"],
                provider=row["provider"],
                fetched_at=row["fetched_at"],
                airline=row["airline"] or "",
                stops=row["stops"],
                booking_url=row["booking_url"] or "",
            )
            for row in rows
        ]

    def get_route_daily_trend(
        self,
        route_id: str,
        today: date,
        window_days: int = 180,
    ) -> list[dict[str, Any]]:
        """Return per-scrape_date min/avg price trend for future trips."""
        today_str = today.isoformat()
        cutoff_str = (today - timedelta(days=window_days)).isoformat()
        rows = self._conn.execute(
            """
            SELECT scrape_date,
                   MIN(price) AS min_price,
                   AVG(price) AS avg_price,
                   COUNT(*) AS sample_count
            FROM price_observations
            WHERE route_id = ?
              AND scrape_date >= ?
              AND outbound_date >= ?
            GROUP BY scrape_date
            ORDER BY scrape_date ASC
            """,
            (route_id, cutoff_str, today_str),
        ).fetchall()
        return [
            {
                "date": str(row["scrape_date"]),
                "min_price": round(float(row["min_price"]), 2),
                "avg_price": round(float(row["avg_price"]), 2),
                "count": int(row["sample_count"]),
            }
            for row in rows
        ]

    def get_recent_alerts(self, limit: int = 50) -> list[dict[str, Any]]:
        """Return most recent recorded deal alerts."""
        rows = self._conn.execute(
            """
            SELECT route_id, outbound_date, return_date, alerted_price,
                   threshold_price, mean_price, sd_price, z_score, sent_at
            FROM alerts_sent
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [
            {
                "route_id": str(row["route_id"]),
                "outbound_date": str(row["outbound_date"]),
                "return_date": str(row["return_date"]),
                "alerted_price": float(row["alerted_price"]),
                "threshold_price": round(float(row["threshold_price"]), 2),
                "mean_price": round(float(row["mean_price"]), 2),
                "sd_price": round(float(row["sd_price"]), 2),
                "z_score": round(float(row["z_score"]), 2),
                "sent_at": str(row["sent_at"]),
            }
            for row in rows
        ]

    def get_state(self, key: str) -> str | None:
        row = self._conn.execute("SELECT value FROM kv_state WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def set_state(self, key: str, value: str, now: datetime | None = None) -> None:
        ts = (now or datetime.now(timezone.utc)).isoformat()
        self._conn.execute(
            """
            INSERT INTO kv_state (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (key, value, ts),
        )
        self._conn.commit()
