"""Base abstractions and stdlib HTTP helpers for flight data providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
import json
import logging
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from src.models import FareQuote, RouteQuery

logger = logging.getLogger(__name__)


class ProviderError(RuntimeError):
    """Raised when a provider fails to retrieve flight prices."""


class ProviderConfigError(ProviderError):
    """Raised when required provider credentials or dependencies are missing."""


class FlightProvider(ABC):
    """Abstract base class for pluggable flight price data sources."""

    name: str = "base"
    supports_calendar_api: bool = False

    @abstractmethod
    def fetch_route_fares(self, query: RouteQuery) -> list[FareQuote]:
        """Fetch round-trip fare quotes for the specified route query."""


def _safe_endpoint_label(url: str) -> str:
    parsed = urlsplit(url)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"


def http_get_json(
    url: str,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    max_retries: int = 3,
) -> dict[str, Any]:
    """Execute a GET request expecting a JSON response, with retries on 429/5xx."""
    full_url = url
    if params:
        clean_params = {k: v for k, v in params.items() if v is not None}
        full_url = f"{url}?{urlencode(clean_params)}"

    req_headers = {
        "Accept": "application/json",
        "User-Agent": "FlightDealTracker/1.0",
    }
    if headers:
        req_headers.update(headers)

    safe_url = _safe_endpoint_label(url)
    last_error: Exception | None = None

    for attempt in range(max_retries):
        req = Request(full_url, headers=req_headers, method="GET")
        try:
            with urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw)
        except HTTPError as exc:
            status = exc.code
            body_preview = ""
            try:
                body_preview = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            if status in (429, 500, 502, 503, 504) and attempt + 1 < max_retries:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                delay = float(retry_after) if retry_after and retry_after.isdigit() else (2.0**attempt)
                logger.warning(
                    "HTTP %s from %s; retrying in %.1fs (%d/%d)",
                    status,
                    safe_url,
                    delay,
                    attempt + 1,
                    max_retries,
                )
                time.sleep(min(delay, 30.0))
                last_error = exc
                continue
            raise ProviderError(
                f"HTTP {status} from {safe_url}: {body_preview or exc.reason}"
            ) from exc
        except URLError as exc:
            last_error = exc
            if attempt + 1 < max_retries:
                delay = 2.0**attempt
                logger.warning("Network error for %s (%s); retrying in %.1fs", safe_url, exc.reason, delay)
                time.sleep(delay)
                continue
            raise ProviderError(f"Network error contacting {safe_url}: {exc.reason}") from exc
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Invalid JSON returned by {safe_url}: {exc}") from exc

    raise ProviderError(f"Failed GET {safe_url}: {last_error}")


def http_post_form_json(
    url: str,
    data: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    max_retries: int = 3,
) -> dict[str, Any]:
    """Execute a form-urlencoded POST request expecting JSON."""
    encoded = urlencode(data).encode("utf-8")
    req_headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
        "User-Agent": "FlightDealTracker/1.0",
    }
    if headers:
        req_headers.update(headers)

    safe_url = _safe_endpoint_label(url)
    last_error: Exception | None = None

    for attempt in range(max_retries):
        req = Request(url, data=encoded, headers=req_headers, method="POST")
        try:
            with urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            status = exc.code
            body_preview = ""
            try:
                body_preview = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            if status in (429, 500, 502, 503, 504) and attempt + 1 < max_retries:
                time.sleep(2.0**attempt)
                last_error = exc
                continue
            raise ProviderError(
                f"HTTP {status} from {safe_url}: {body_preview or exc.reason}"
            ) from exc
        except URLError as exc:
            last_error = exc
            if attempt + 1 < max_retries:
                time.sleep(2.0**attempt)
                continue
            raise ProviderError(f"Network error contacting {safe_url}: {exc.reason}") from exc
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Invalid JSON returned by {safe_url}: {exc}") from exc

    raise ProviderError(f"Failed POST {safe_url}: {last_error}")
