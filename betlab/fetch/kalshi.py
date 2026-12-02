"""Kalshi public trade API (no key): markets and events, paced and retried.

Kalshi throttles anonymous clients, so every call waits until ``MIN_INTERVAL``
seconds have passed since the previous one (one clock for the whole process,
shared by every caller), and HTTP 429 / 5xx answers are retried with a growing
back-off.  ``fetch`` (same signature as ``betlab.fetch.fetch_json``) and
``sleep`` are injectable so tests never touch the network.

Prices come back as dollar strings (``yes_bid_dollars`` "0.4800") and sizes as
fixed-point strings (``volume_fp`` "16910.58"); ``betlab.kalshi.quote`` reads
them.
"""

from __future__ import annotations

import re
import time
from typing import Callable, List, Optional
from urllib.parse import urlencode

from . import FetchError, fetch_json

BASE = "https://api.elections.kalshi.com/trade-api/v2"
MIN_INTERVAL = 2.0       # seconds between calls
RETRIES = 4              # extra attempts after the first
BACKOFF = 3.0            # seconds, doubled on each retry
RATE_LIMIT_WAIT = 10.0   # a 429 waits at least this long, times the attempt number
PAGE_LIMIT = 1000        # markets per page (the API maximum)
MAX_PAGES = 50

_clock = {"last": None}  # monotonic time of the previous call
_now = time.monotonic


def _status(exc: FetchError) -> Optional[int]:
    """HTTP status behind a FetchError, or None for a network error."""
    code = getattr(exc.__cause__, "code", None)
    if isinstance(code, int):
        return code
    m = re.search(r"HTTP (\d{3})", str(exc))
    return int(m.group(1)) if m else None


def _pace(sleep: Callable[[float], None]) -> None:
    last = _clock["last"]
    if last is not None:
        wait = MIN_INTERVAL - (_now() - last)
        if wait > 0:
            sleep(wait)
    _clock["last"] = _now()


def url_for(path: str, params: Optional[dict] = None) -> str:
    url = path if path.startswith("http") else BASE + path
    q = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    return url + (("&" if "?" in url else "?") + urlencode(q) if q else "")


def get(path: str, fetch: Optional[Callable] = None, sleep: Optional[Callable[[float], None]] = None,
        params: Optional[dict] = None) -> dict:
    """GET one endpoint (``/markets``...) and return the decoded JSON, paced and retried."""
    fetch = fetch or fetch_json
    sleep = sleep or time.sleep
    url = url_for(path, params)
    for attempt in range(RETRIES + 1):
        _pace(sleep)
        try:
            data, _ = fetch(url, timeout=30)
            return data
        except FetchError as exc:
            code = _status(exc)
            # 4xx other than 429 will not fix itself; rate limits, server errors and drops might
            if (code is not None and code != 429 and code < 500) or attempt == RETRIES:
                raise
            wait = BACKOFF * 2 ** attempt
            if code == 429:
                wait = max(wait, RATE_LIMIT_WAIT * (attempt + 1))
            sleep(wait)
    raise FetchError(f"Kalshi request failed: {url}")  # not reached


def markets(series: Optional[str] = None, event_ticker: Optional[str] = None, status: Optional[str] = "open",
            fetch: Optional[Callable] = None, sleep: Optional[Callable[[float], None]] = None,
            max_pages: int = MAX_PAGES) -> List[dict]:
    """Every market of a series and/or event, following the pagination cursor."""
    params = {"series_ticker": series, "event_ticker": event_ticker, "status": status, "limit": PAGE_LIMIT}
    out: List[dict] = []
    cursor = ""
    for _ in range(max_pages):
        d = get("/markets", fetch, sleep, {**params, "cursor": cursor})
        page = d.get("markets") or []
        out += page
        cursor = d.get("cursor") or ""
        if not cursor or not page:
            break
    return out


def events(series: str, status: Optional[str] = "open", fetch: Optional[Callable] = None,
           sleep: Optional[Callable[[float], None]] = None, nested: bool = False,
           max_pages: int = MAX_PAGES) -> List[dict]:
    """Every event of a series (``nested`` also returns each event's markets)."""
    params = {"series_ticker": series, "status": status, "limit": 200,
              "with_nested_markets": "true" if nested else None}
    out: List[dict] = []
    cursor = ""
    for _ in range(max_pages):
        d = get("/events", fetch, sleep, {**params, "cursor": cursor})
        page = d.get("events") or []
        out += page
        cursor = d.get("cursor") or ""
        if not cursor or not page:
            break
    return out


def last_trade(ticker: str, before_ts: int, fetch: Optional[Callable] = None,
               sleep: Optional[Callable[[float], None]] = None) -> Optional[dict]:
    """The last trade of one market at or before a Unix time, or None (the API lists trades newest first)."""
    d = get("/markets/trades", fetch, sleep, {"ticker": ticker, "max_ts": int(before_ts), "limit": 1})
    trades = d.get("trades") or []
    return trades[0] if trades else None
