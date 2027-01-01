"""NBA prop lines from ESPN's public odds feed, and the arithmetic of the paper test (standard library only).

ESPN keeps every player prop of a finished game with its opening and its closing line and price: DraftKings
(provider 100) from the 2026-27 season, ESPN BET (provider 58) from December 2023 to November 2025.  Upcoming
games show DraftKings' current prices the same way, which is what the paper test bets on.

A compact row is ``[type_id, type_name, athlete_id, price, line, open_price, open_line, updated, side, open_side]``.
DraftKings rows carry no side: the first row of a pair is the over (checked against 46,000 graded lines).
"""

from __future__ import annotations

import gzip
import json
import math
import sys
import time
from pathlib import Path
from statistics import NormalDist
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from betlab.fetch import FetchError, fetch_json  # noqa: E402
from betlab.odds import american_to_decimal, devig  # noqa: E402

CORE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events"
SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
DRAFTKINGS, ESPN_BET = 100, 58

# ESPN type id -> (name, the box-score stats it adds up)
MARKETS: Dict[int, Tuple[str, Tuple[str, ...]]] = {
    1: ("points", ("points",)),
    2: ("assists", ("assists",)),
    3: ("rebounds", ("rebounds",)),
    4: ("threes", ("threes",)),
    5: ("steals", ("steals",)),
    6: ("blocks", ("blocks",)),
    87: ("pts+ast", ("points", "assists")),
    88: ("pts+reb", ("points", "rebounds")),
    89: ("reb+ast", ("rebounds", "assists")),
    90: ("pts+reb+ast", ("points", "rebounds", "assists")),
}
# Box-score stats kept per player-game, in the order the model reads them.
STATS = ("minutes", "points", "assists", "rebounds", "threes", "steals", "blocks", "fg3a", "fga", "fta", "tov", "oreb")

# The book's no-vig closing price leans toward overs.  Correction fitted on 222,749 closing lines of the 2023-24 to
# fall 2025 seasons (logistic regression of the result on the closing log-odds plus one term per market); fixed on
# Dec 25, 2026, before the paper test began.
CLOSE_SLOPE = 0.929
CLOSE_TILT = {1: -0.045, 2: -0.036, 3: -0.087, 4: -0.045, 5: -0.108, 6: -0.087, 87: -0.022, 88: -0.041, 89: -0.120, 90: -0.033}
# Spread of results around the line: variance = a * line + b * line^2, fitted on the same closing lines.
SPREAD: Dict[int, Tuple[float, float]] = {
    1: (4.0328, -0.0603), 2: (1.8145, -0.1137), 3: (1.5002, -0.0196), 4: (2.3406, -0.4782), 5: (2.2819, -0.8648),
    6: (1.6957, -0.3015), 87: (3.8204, -0.0477), 88: (4.0018, -0.0465), 89: (1.6759, -0.0158), 90: (3.9784, -0.0417),
}

ND = NormalDist()


def get(url: str, tries: int = 4) -> Optional[dict]:
    """GET with a few retries; None when ESPN has nothing there (404)."""
    for k in range(tries):
        try:
            return fetch_json(url, timeout=40)[0]
        except FetchError as exc:
            if "HTTP 404" in str(exc):
                return None
            if k == tries - 1:
                raise
            time.sleep(2.0 * (k + 1))
    return None


def athlete_id(item: dict) -> str:
    ref = (item.get("athlete") or {}).get("$ref", "")
    return ref.split("/athletes/")[-1].split("?")[0] if ref else ""


def compact(item: dict) -> list:
    odds = item.get("odds") or {}
    price, line = odds.get("american") or {}, odds.get("total") or {}
    side = [k for k in (item.get("current") or {}) if k != "target"]
    open_side = [k for k in (item.get("open") or {}) if k != "target"]
    kind = item.get("type") or {}
    return [str(kind.get("id", "")), kind.get("name", ""), athlete_id(item), price.get("value"), line.get("value"), price.get("open"),
            line.get("open"), item.get("lastUpdated"), side[0] if side else "", open_side[0] if open_side else ""]


def event_props(event_id, provider: int = DRAFTKINGS) -> List[list]:
    """Every prop row of one game (all pages); [] when the book has none."""
    rows: List[list] = []
    page = pages = 1
    while page <= pages:
        d = get(f"{CORE}/{event_id}/competitions/{event_id}/odds/{provider}/propBets?limit=1000&page={page}")
        if not d:
            break
        pages = d.get("pageCount") or 1
        rows += [compact(x) for x in d.get("items", [])]
        page += 1
    return rows


def _price(text) -> Optional[float]:
    if text in (None, ""):
        return None
    try:
        return american_to_decimal(100.0 if str(text).strip().lower() in ("even", "ev") else float(text))
    except (TypeError, ValueError):
        return None


def _num(text) -> Optional[float]:
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def usable(over: Optional[float], under: Optional[float], lo: float = 1.02, hi: float = 1.14) -> bool:
    """A main line: both sides priced, a normal margin, and neither side a long shot (alternate lines fail this)."""
    if not over or not under:
        return False
    return lo <= 1 / over + 1 / under <= hi and max(over, under) <= 3.0 and min(over, under) >= 1.4


def main_lines(rows: Iterable[Sequence], provider: int = DRAFTKINGS) -> List[dict]:
    """One record per player and market: opening and latest line with both decimal prices (None where unusable)."""
    groups: Dict[Tuple[int, str], List[Sequence]] = {}
    for r in rows:
        if r[2] and str(r[0]).isdigit() and int(r[0]) in MARKETS:
            groups.setdefault((int(r[0]), r[2]), []).append(r)
    out = []
    for (market, athlete), rs in groups.items():
        if provider == DRAFTKINGS:
            if len(rs) != 2:
                continue
            over, under = rs
        else:
            sides: Dict[tuple, dict] = {}
            for r in rs:
                side = r[8] or r[9]
                if side in ("over", "under") and r[4]:
                    sides.setdefault((r[4], (r[7] or "")[:13]), {})[side] = r
            both = [(v["over"], v["under"]) for v in sides.values() if len(v) == 2]
            both = [p for p in both if usable(_price(p[0][3]), _price(p[1][3]))]
            if not both:
                continue
            over, under = max(both, key=lambda p: p[0][7] or "")
        last = (_num(over[4]), _price(over[3]), _price(under[3]))
        first = (_num(over[6]), _price(over[5]), _price(under[5]))
        if over[4] != under[4] or not usable(last[1], last[2]):
            last = (None, None, None)
        if over[6] != under[6] or not usable(first[1], first[2]):
            first = (None, None, None)
        if last[0] is None and first[0] is None:
            continue
        out.append({"market": market, "athlete": athlete, "open": first, "last": last, "updated": over[7] or ""})
    return out


# ---------------------------------------------------------------------- arithmetic of the paper test

def spread_of(market: int, line: float) -> float:
    """Standard deviation of a player's result around a line."""
    a, b = SPREAD[market]
    m = max(line, 0.3)
    return math.sqrt(max(a * m + b * m * m, 0.15))


def novig_over(over: float, under: float) -> float:
    return devig([over, under], "power")[0]


def move_line(p_over: float, line: float, to: float, sd: float) -> float:
    """Chance of the over at another line, given the chance at this one (normal spread of results)."""
    if line == to:
        return p_over
    return ND.cdf(ND.inv_cdf(min(max(p_over, 1e-4), 1 - 1e-4)) + (line - to) / sd)


def fair_close(market: int, line: float, over: float, under: float) -> float:
    """Chance of the over at the closing line: the no-vig price, corrected for its known lean toward overs."""
    p = novig_over(over, under)
    x = CLOSE_SLOPE * math.log(p / (1 - p)) + CLOSE_TILT[market]
    return 1 / (1 + math.exp(-x))


def close_value(pick: dict, close: Sequence[Optional[float]], line: Optional[float] = None, price: Optional[float] = None
                ) -> Optional[float]:
    """Average profit per $1 of a pick, judged by the book's own closing price; None without a usable close."""
    if close[0] is None:
        return None
    line = pick["line"] if line is None else line
    price = pick["price"] if price is None else price
    sd = spread_of(pick["market"], pick["line"])
    p = move_line(fair_close(pick["market"], *close), close[0], line, sd)
    return (p if pick["side"] == "over" else 1 - p) * price - 1


def result_of(side: str, line: float, actual: float) -> str:
    if actual == line:
        return "push"
    return "win" if (actual > line) == (side == "over") else "loss"


def profit(result: str, price: float) -> float:
    return {"win": price - 1, "loss": -1.0}.get(result, 0.0)


def cluster_mean(values: Sequence[float], groups: Sequence) -> Tuple[float, float]:
    """Mean and its standard error when results in the same game move together."""
    n = len(values)
    if n == 0:
        return float("nan"), float("nan")
    m = sum(values) / n
    by: Dict[object, float] = {}
    for v, g in zip(values, groups):
        by[g] = by.get(g, 0.0) + v - m
    return m, math.sqrt(sum(s * s for s in by.values())) / n


# The gate, fixed on Dec 25, 2026, before the first paper pick.  Change it only with the docs and tests, never because
# of a recent run.
GATE = {"min_closes": 100, "min_days": 7, "pass_value": 0.02, "pass_t": 2.0, "fail_after": 200, "fail_t": 1.0}


def gate(values: Sequence[float], games: Sequence, days: int, returns: Sequence[float] = (), rgames: Sequence = ()) -> dict:
    """Paper-test verdict.  Decided by value at the closing price, the signal that settles soonest; results can only veto."""
    n = len(values)
    m, se = cluster_mean(values, games)
    t = m / se if n and se > 0 else 0.0
    r, rse = cluster_mean(returns, rgames)
    rt = r / rse if returns and rse > 0 else 0.0
    if n < GATE["min_closes"] or days < GATE["min_days"]:
        status, why = "collecting", f"{n} closing prices over {days} days; needs {GATE['min_closes']} over {GATE['min_days']}"
    elif m <= 0 or (n >= GATE["fail_after"] and t < GATE["fail_t"]):
        status, why = "stopped", "at the closing price the picks are not worth what was paid"
    elif m >= GATE["pass_value"] and t >= GATE["pass_t"] and rt > -GATE["pass_t"]:
        status, why = "proven", "worth clearly more than their price at the close, and results do not contradict it"
    else:
        status, why = "watch", "positive at the close but short of the mark"
    return {"status": status, "why": why, "n": n, "days": days, "close_value": m, "close_t": t, "return": r, "return_se": rse, "return_t": rt}


def read_gz(path: Path) -> dict:
    with gzip.open(path, "rt") as f:
        return json.load(f)


def write_gz(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt") as f:
        json.dump(obj, f, separators=(",", ":"))
    tmp.replace(path)
