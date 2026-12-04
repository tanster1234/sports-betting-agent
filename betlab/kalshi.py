"""DraftKings vs the Kalshi exchange: fair prices, liquidity and value, plus an anytime-TD board.

Kalshi is an exchange.  Each market is a yes/no contract that pays $1, quoted as a bid and an ask
in dollars, so its mid is close to a no-vig probability: a free sharp reference for the DraftKings
main lines on ESPN's scoreboard.

Rules:
  * a quote is only as good as its width and volume.  A row is *liquid* when the market is trading,
    the bid-ask width is at most 2c and at least 500 contracts have traded; other mids are shown
    but never called value;
  * every row has two EVs: ``ev_mid`` at the mid and ``ev_low`` at the side's conservative
    probability (what the exchange would pay you for it: the yes bid, or one minus the yes ask).
    A row is *value* only when it is liquid, priced from exact strikes and ``ev_low`` clears the
    profile's bar for the market; ``bet_only_at`` is the worst book price that would clear it;
  * games are matched to Kalshi events by team names plus time (the event's occurrence within
    +-36 h of kickoff), never by the ticker's date code, which can differ from the game date
    (KXNCAAFGAME-26OCT16TCUBAY kicked off 2026-10-17 23:00 UTC).  Names that fit only in part
    ('Kansas' for Kansas St) need a ticker that carries one of ESPN's abbreviations.  The best
    name fit wins, then the date code, then the start nearest kickoff (the ticker's start time
    when it has one, as MLB's do, else the occurrence less about 3 h), and each event serves one
    game only: the two games of a doubleheader get their own events;
  * spreads and totals come from "wins by over N" / "over N" ladders: the exact strike, or a
    straight line between neighbouring strikes at most ``gap`` apart (none for NFL and college
    spreads, whose margins pile up on 3 and 7).  Bids and asks are interpolated separately; an
    interpolated point carries the smaller neighbour volume and the larger width, and gives a fair
    price but never a value row.  A whole-number line can push: P(push) = P(over N-0.5) - P(over N+0.5).

DraftKings' main lines sit about 4% under the Kalshi fair price (its margin), so an empty value
list is the normal result.  The rows still give fair prices and "bet only at" numbers, and the
anytime-TD board gives the worst price worth taking with and without a profit boost.
"""

from __future__ import annotations

import re
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .boost import MIN_PRICE, min_base_decimal
from .fetch import FetchError, espn, fetch_json
from .fetch import kalshi as api
from .odds import (
    OddsError,
    american_to_decimal,
    decimal_to_american,
    ev,
    format_american,
    format_american_at_least,
    min_price_for_ev,
    parse_price,
)
from .profile import min_ev_for

# Kalshi series per league.  gap_* = widest strike gap bridged by interpolation (0 = exact strike only).
LEAGUES: Dict[str, dict] = {
    # college margins pile up on 3 and 7 too: a line between strikes would cross them
    "ncaaf": {"game": "KXNCAAFGAME", "spread": "KXNCAAFSPREAD", "total": "KXNCAAFTOTAL", "gap_spread": 0.0,
              "espn_query": "&groups=80&limit=300"},          # groups=80: every FBS game, not just the top 25
    "nfl": {"game": "KXNFLGAME", "spread": "KXNFLSPREAD", "total": "KXNFLTOTAL", "gap_spread": 0.0, "gap_total": 1.0},
    "nhl": {"game": "KXNHLGAME", "spread": "KXNHLSPREAD", "total": "KXNHLTOTAL"},
    "mlb": {"game": "KXMLBGAME", "spread": "KXMLBSPREAD", "total": "KXMLBTOTAL"},
    "wnba": {"game": "KXWNBAGAME", "spread": "KXWNBASPREAD", "total": "KXWNBATOTAL"},
    "nba": {"game": "KXNBAGAME", "spread": "KXNBASPREAD", "total": "KXNBATOTAL"},
}
KINDS = ("game", "spread", "total")
MARKET = {"game": "moneyline", "spread": "spread", "total": "total"}   # profile min_ev keys
TD_SERIES = "KXNFLTD"
GAP = 3.0
WINDOW_H = 36.0
GAME_H = 3.0              # Kalshi's occurrence is about the start plus 3 h (KXMLBGAME, KXNFLGAME, KXNFLTD)
MAX_WIDTH = 0.02
MIN_VOLUME = 500.0
# The exchange mid and the book's own no-vig price sat within 5 points of each other on all 3,972 liquid,
# exact rows scanned Nov 2 - Dec 1, 2026 (median 0.75, 99% within 2.9).  A wider gap is far more likely a
# wrong game, team or line, or news one side has not priced, than an edge: the row is flagged, never value.
MAX_BOOK_GAP = 0.05
DAY_CUTOFF_H = 4          # a betting day runs to 4 AM Eastern, so late games stay on their day
TRADING = (None, "active", "open")


# ---------------------------------------------------------------------------
# quotes
# ---------------------------------------------------------------------------

def _f(x) -> Optional[float]:
    if x is None or x == "":
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def quote(m: dict) -> dict:
    """One market in probability units; ``mid`` and ``width`` are None for a one-sided or crossed book."""
    bid, ask = _f(m.get("yes_bid_dollars")), _f(m.get("yes_ask_dollars"))
    ok = bid is not None and ask is not None and bid > 0 and ask > 0 and ask >= bid
    vol = _f(m.get("volume_fp"))
    return {
        "ticker": m.get("ticker"), "event_ticker": m.get("event_ticker"), "title": m.get("title"),
        "sub_title": m.get("yes_sub_title"), "strike": _f(m.get("floor_strike")), "status": m.get("status"),
        "bid": bid, "ask": ask,
        "mid": round((bid + ask) / 2, 6) if ok else None,
        "width": round(ask - bid, 6) if ok else None,
        "volume": vol if vol is not None else (_f(m.get("volume")) or 0.0),
        "volume_24h": _f(m.get("volume_24h_fp")),
        "open_interest": _f(m.get("open_interest_fp")),
        "occurrence": m.get("occurrence_datetime") or m.get("expected_expiration_time"),
    }


def liquid(width: Optional[float], volume: Optional[float], trading: bool = True,
           max_width: float = MAX_WIDTH, min_volume: float = MIN_VOLUME) -> bool:
    """Tight enough and traded enough for the mid to count as a fair price."""
    return bool(trading and width is not None and volume is not None
                and width <= max_width + 1e-9 and volume >= min_volume)


# ---------------------------------------------------------------------------
# names, dates and event matching
# ---------------------------------------------------------------------------

def norm(name) -> str:
    """'San José St.' -> 'san jose state'; 'Texas A&M' -> 'texas a and m'; drops 'university' / 'the'."""
    s = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"['`’]", "", s).replace("&", " and ")       # Hawai'i -> hawaii
    s = re.sub(r"\bst\.", "state ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"\bst\b", "state", s)
    return " ".join(w for w in s.split() if w not in ("university", "the"))


_GAME_SEP = re.compile(r"\s*@\s*|\s+(?:at|vs\.?|v\.?)\s+|\s+-\s+", re.I)


def game_sides(game) -> List[str]:
    """The two teams a game label names, each through ``norm``: 'San José St @ UTEP', 'San Jose State
    at UTEP' and 'UTEP vs San Jose St.' give the same pair.  A label without two sides gives itself."""
    whole = norm(game)
    sides = [norm(s) for s in _GAME_SEP.split(str(game or ""))]
    sides = [s for s in sides if s]
    return sides if len(sides) == 2 else ([whole] if whole else [])


def game_key(game) -> str:
    """One key per game however it is written ('TCU @ Baylor', 'Baylor vs TCU' -> 'baylor vs tcu'):
    the two teams in sorted order, for exposure keys that must match across sources."""
    return " vs ".join(sorted(game_sides(game)))


def same_game(want, game) -> bool:
    """True when ``game`` is the game ``want`` names: the same two teams in either order, accents,
    case and St/State ignored.  A one-team ``want`` ('Indiana') matches a game with that team on
    either side, never one whose name only contains it ('North Texas' for 'Texas')."""
    w, g = game_sides(want), game_sides(game)
    if not w or not g:
        return False
    return sorted(w) == sorted(g) if len(w) == 2 else w[0] in g


_TEAM_KEYS = ("location", "shortDisplayName", "displayName", "name", "abbreviation")


def _name_score(n: str, c: str) -> float:
    """100 for the same name; less for one name inside the other ('kansas' in 'kansas state')."""
    if not n or not c:
        return 0.0
    if n == c:
        return 100.0
    short, long_ = (n, c) if len(n) <= len(c) else (c, n)
    if len(short) < 3:
        return 0.0
    if f" {short} " in f" {long_} ":
        return 50.0 * len(short) / len(long_)
    if long_.startswith(short):                     # 'los angeles r' vs 'los angeles rams'
        return 40.0 * len(short) / len(long_)
    return 0.0


def team_side(name, home: dict, away: dict) -> Optional[str]:
    """'home' or 'away' for a Kalshi team name against ESPN team dicts; None when unclear."""
    n = norm(name)
    if not n:
        return None

    def score(team):
        s = [_name_score(n, norm(team.get(k))) for k in _TEAM_KEYS]
        return max(s), sum(s)

    sh, sa = score(home or {}), score(away or {})
    # equal best scores: partial matches fall back to the sum ('los angeles r' fits the Rams' full
    # name too), but an exact match on both sides ('Los Angeles' vs LAC and LAR) stays ambiguous
    if sh == sa or max(sh[0], sa[0]) == 0 or sh[0] == sa[0] == 100.0:
        return None
    return "home" if sh > sa else "away"


def sides_by_name(names: Iterable[str], home: dict, away: dict) -> Dict[str, Optional[str]]:
    """Side of each team name in one matched event.  With exactly two names, one recognised name
    gives the other the remaining side; two names on the same side are both dropped."""
    uniq = list(dict.fromkeys(n for n in names if n))
    sides = {n: team_side(n, home, away) for n in uniq}
    if len(uniq) == 2:
        a, b = uniq
        if sides[a] and sides[a] == sides[b]:
            return {a: None, b: None}
        other = {"home": "away", "away": "home"}
        if sides[a] and not sides[b]:
            sides[b] = other[sides[a]]
        elif sides[b] and not sides[a]:
            sides[a] = other[sides[b]]
    return sides


_RULES = re.compile(r"\b(?:in|wins) the (.+?) vs\.? (.+) game (?:originally )?scheduled", re.I)
_SPORT = re.compile(r"\s+(?:(?:men'?s |women'?s )?(?:college|pro|professional) (?:football|basketball|baseball|hockey)"
                    r"|ncaa(?: football| basketball)?|nfl|nba|wnba|mlb|nhl|football|basketball|baseball|hockey)$", re.I)
_WINS_BY = re.compile(r"^(.+?) wins (?:the game )?by\b", re.I)


def rules_teams(text) -> List[str]:
    """['TCU', 'Baylor'] from '... in the TCU vs Baylor college football game originally scheduled ...'."""
    m = _RULES.search(text or "")
    return [m.group(1).strip(), _SPORT.sub("", m.group(2).strip())] if m else []


def _market_names(m: dict, kind: str) -> List[str]:
    sub = (m.get("yes_sub_title") or "").strip()
    names = rules_teams(m.get("rules_primary"))
    if kind == "game" and sub and sub.lower() not in ("tie", "draw"):
        names.append(sub)                           # moneyline markets are titled by the team
    elif kind == "spread":
        w = _WINS_BY.match(sub)
        if w:
            names.append(w.group(1))
    return names


_MONTHS = {m: i for i, m in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
                                       "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), 1)}
_CODE = re.compile(r"^(\d{2})([A-Z]{3})(\d{2})(\d{4})?(.*)$")


def _code(event_ticker: str) -> Tuple[Optional[date], Optional[str], str]:
    """(date, HHMM start or None, team key) from an event ticker's code."""
    part = str(event_ticker or "").split("-", 1)[1] if "-" in str(event_ticker or "") else ""
    m = _CODE.match(part)
    if not m or m.group(2) not in _MONTHS:
        return None, None, part
    try:
        return date(2000 + int(m.group(1)), _MONTHS[m.group(2)], int(m.group(3))), m.group(4), m.group(5)
    except ValueError:
        return None, None, m.group(5)


def date_code(event_ticker: str) -> Tuple[Optional[date], str]:
    """(date, team key): 'KXNCAAFGAME-26OCT16TCUBAY' -> (2026-10-16, 'TCUBAY'); MLB adds a time, '26OCT172000TBCLE'."""
    day, _, key = _code(event_ticker)
    return day, key


def ticker_start(event_ticker: str) -> Optional[datetime]:
    """The start time a ticker carries, in Eastern time (MLB): 'KXMLBGAME-26OCT152000MILLAD' -> 2026-10-16 00:00 UTC."""
    day, hhmm, _ = _code(event_ticker)
    if day is None or not hhmm or int(hhmm[:2]) > 23 or int(hhmm[2:]) > 59:
        return None
    return datetime(day.year, day.month, day.day, int(hhmm[:2]), int(hhmm[2:]), tzinfo=_eastern()).astimezone(timezone.utc)


def _dt(iso) -> Optional[datetime]:
    if not iso:
        return None
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _eastern():
    try:
        return ZoneInfo("America/New_York")
    except (ZoneInfoNotFoundError, ValueError):       # no time-zone database: Eastern standard time
        return timezone(timedelta(hours=-5))


def betting_day(iso, cutoff_h: float = DAY_CUTOFF_H) -> Optional[date]:
    """Eastern date of a time, counting the small hours (before ``cutoff_h``) as the previous day."""
    t = _dt(iso)
    return (t.astimezone(_eastern()) - timedelta(hours=cutoff_h)).date() if t else None


def group_events(markets: Iterable[dict], cfg: dict) -> Dict[str, List[dict]]:
    """Markets -> {'game'|'spread'|'total': [event]}; an event keeps its markets, names, time and date code."""
    kind_of = {cfg[k]: k for k in KINDS}
    by: Dict[str, List[dict]] = {}
    for m in markets:
        et = m.get("event_ticker") or ""
        if et.split("-")[0] in kind_of:
            by.setdefault(et, []).append(m)
    out: Dict[str, List[dict]] = {k: [] for k in KINDS}
    for et, ms in sorted(by.items()):
        kind = kind_of[et.split("-")[0]]
        day, key = date_code(et)
        times = [_dt(m.get("occurrence_datetime") or m.get("expected_expiration_time")) for m in ms]
        occ = min((t for t in times if t), default=None)
        names = list(dict.fromkeys(n for m in ms for n in _market_names(m, kind)))
        out[kind].append({"event_ticker": et, "kind": kind, "markets": ms, "date_code": day, "key": key,
                          "occurrence": occ, "names": names,
                          "start": ticker_start(et) or (occ - timedelta(hours=GAME_H) if occ else None)})
    return out


def name_fit(names: Iterable[str], home: dict, away: dict) -> Dict[str, float]:
    """Best name score per side among an event's team names (100 = the same name, 0 = not named)."""
    best = {"home": 0.0, "away": 0.0}
    for n in names:
        side = team_side(n, home, away)
        if side:
            team, nn = (home if side == "home" else away), norm(n)
            best[side] = max(best[side], max(_name_score(nn, norm(team.get(k))) for k in _TEAM_KEYS))
    return best


def event_candidates(game: dict, events: Sequence[dict], window_h: float = WINDOW_H,
                     linked_keys: Iterable[str] = ()) -> Tuple[List[Tuple[tuple, dict]], str]:
    """Kalshi events that can be this ESPN game's, best first, as (rank, event); plus why none can.

    Names: both teams named exactly; or named only in part ('Miami (FL)' for ESPN 'Miami') with a
    ticker key that starts or ends with one of ESPN's abbreviations (FSUMIA), so 'Kansas vs
    Oklahoma' (KUOU) is not Kansas St @ Oklahoma St; or a ticker key equal to ESPN's two
    abbreviations ('LTULM' for LT @ ULM, whom Kalshi calls 'Louisiana-Monroe' and ESPN 'UL Monroe')
    or to the key of an event already matched for this game.  Time: the occurrence within
    ``window_h`` of kickoff; the date code never excludes an event.  Rank: exact names (or a
    matching key) first, then the better name fit, then an event dated on the game's Eastern date,
    then the start nearest kickoff (the ticker's start time, or the occurrence less ``GAME_H``).
    """
    abbr = [re.sub(r"[^A-Z0-9]", "", str(game[s].get("abbreviation") or "").upper()) for s in ("away", "home")]
    keys = set(linked_keys) | ({abbr[0] + abbr[1], abbr[1] + abbr[0]} if all(abbr) else set())
    out: List[Tuple[tuple, dict]] = []
    why = "no open Kalshi event names both teams"
    for e in events:
        fit, key = name_fit(e["names"], game["home"], game["away"]), e["key"] or ""
        exact, keyed = fit["home"] == fit["away"] == 100.0, bool(key) and key in keys
        both = fit["home"] > 0 and fit["away"] > 0
        if not (keyed or both):
            continue
        if not (keyed or exact or any(a and (key.startswith(a) or key.endswith(a)) for a in abbr)):
            why = f"{e['event_ticker']} names the teams only in part and its ticker has neither {abbr[0]} nor {abbr[1]}"
            continue
        named = "names both teams" if both else "has this game's ticker key"
        rank = (not (exact or keyed), -(fit["home"] + fit["away"]), e["date_code"] != game["et_date"])
        when = e["occurrence"] or e["start"]
        if when is None or game["kickoff"] is None:
            if e["date_code"] is not None and e["date_code"] == game["et_date"]:
                out.append((rank + (window_h, e["event_ticker"]), e))
            else:
                why = f"{e['event_ticker']} {named} but has no time to check"
            continue
        hours = (when - game["kickoff"]).total_seconds() / 3600
        if abs(hours) > window_h:
            why = f"{e['event_ticker']} {named} but occurs {hours:+.0f} h from kickoff (window ±{window_h:g} h)"
            continue
        off = abs(((e["start"] or when) - game["kickoff"]).total_seconds()) / 3600
        out.append((rank + (off, e["event_ticker"]), e))
    out.sort(key=lambda c: c[0])
    return out, why


def match_event(game: dict, events: Sequence[dict], window_h: float = WINDOW_H,
                linked_keys: Iterable[str] = ()) -> Tuple[Optional[dict], str]:
    """The best Kalshi event for one ESPN game (``event_candidates``): (event or None, reason when None)."""
    cands, why = event_candidates(game, events, window_h, linked_keys)
    return (cands[0][1], "") if cands else (None, why)


def assign_events(games: Sequence[dict], events: Dict[str, List[dict]], window_h: float = WINDOW_H
                  ) -> Tuple[List[Dict[str, dict]], List[Dict[str, str]]]:
    """Each game's event per kind, best fits first across the slate, so no event serves two games
    (the two games of a doubleheader, or 'Kansas @ X' and 'Kansas St @ Y').  A second pass links
    events by the ticker key of one already matched for the game (a total whose rules name no
    teams).  Returns ([{kind: event}], [{kind: reason when unmatched}]) in game order."""
    matched: List[Dict[str, dict]] = [{} for _ in games]
    why: List[Dict[str, str]] = [{} for _ in games]
    owner: Dict[str, str] = {}
    for linked in (False, True):
        pairs = []
        for i, g in enumerate(games):
            keys = {e["key"] for e in matched[i].values() if e["key"]}
            if linked and not keys:
                continue
            for kind in KINDS:
                if kind in matched[i]:
                    continue
                cands, reason = event_candidates(g, events[kind], window_h, keys if linked else ())
                if not linked:
                    why[i][kind] = reason
                pairs += [(rank, i, kind, e) for rank, e in cands]
        pairs.sort(key=lambda p: p[:3])
        for _, i, kind, e in pairs:
            if kind in matched[i]:
                continue
            if e["event_ticker"] in owner:
                why[i][kind] = f"{e['event_ticker']} fits {owner[e['event_ticker']]} better"
                continue
            matched[i][kind] = e
            owner[e["event_ticker"]] = f"{games[i]['label']} ({games[i]['start']})"
    return matched, why


# ---------------------------------------------------------------------------
# fair probabilities
# ---------------------------------------------------------------------------

def _close(win: Optional[str], no: bool = False, push: Optional[Sequence[Optional[str]]] = None,
           other: Optional[str] = None) -> Optional[dict]:
    """The market(s) a row's closing price comes from: ``win`` is the ticker whose last trade before the
    start is the chance of winning (``TICKER:no`` for the NO side, as ``closing_price`` reads it), ``push``
    the two strikes around a whole-number line (P(push) = P(over the lower) - P(over the upper)), and
    ``other`` the other team's market of a moneyline, whose fair chance is the two normalised
    (win / (win + other)), as its mid is.  None when a ticker is missing, as for a point between strikes."""
    if not win or (push is not None and not all(push)):
        return None
    return {"win": f"{win}:no" if no else win, "push": list(push) if push else None, "other": other or None}


def moneyline_fair(q_home: dict, q_away: dict) -> Optional[dict]:
    """Normalised mids, plus a band from the bids and asks: p_low_home = bid_h/(bid_h+ask_a)."""
    if q_home.get("mid") is None or q_away.get("mid") is None:
        return None
    bh, ah, ba, aa = q_home["bid"], q_home["ask"], q_away["bid"], q_away["ask"]
    p = q_home["mid"] / (q_home["mid"] + q_away["mid"])
    lo, hi = bh / (bh + aa), ah / (ah + ba)
    common = {"push": 0.0, "width": max(q_home["width"], q_away["width"]),
              "volume": min(q_home["volume"], q_away["volume"]),
              "trading": q_home.get("status") in TRADING and q_away.get("status") in TRADING,
              "exact": True, "strikes": []}
    th, ta = q_home.get("ticker"), q_away.get("ticker")
    both = bool(th and ta)                         # one market alone is not the price this row was judged on
    return {"home": {"p_mid": p, "p_low": lo, "p_high": hi, "close": _close(th, other=ta) if both else None, **common},
            "away": {"p_mid": 1 - p, "p_low": 1 - hi, "p_high": 1 - lo,
                     "close": _close(ta, other=th) if both else None, **common}}


def ladder_point(ladder: Dict[float, dict], x: float, gap: float = GAP) -> Optional[dict]:
    """P(over x) from {strike: quote}: the exact strike, or linear between neighbours <= gap apart."""
    x = round(float(x), 2)
    q = ladder.get(x)
    if q is not None:
        return {"p": q["mid"], "bid": q["bid"], "ask": q["ask"], "volume": q["volume"], "width": q["width"],
                "trading": q.get("status") in TRADING, "exact": True, "strikes": [x], "ticker": q.get("ticker")}
    lo = max((k for k in ladder if k < x), default=None)
    hi = min((k for k in ladder if k > x), default=None)
    if gap <= 0 or lo is None or hi is None or hi - lo > gap + 1e-9:
        return None
    a, b = ladder[lo], ladder[hi]
    t = (x - lo) / (hi - lo)

    def lerp(k):
        return a[k] + (b[k] - a[k]) * t

    return {"p": lerp("mid"), "bid": lerp("bid"), "ask": lerp("ask"),
            "volume": min(a["volume"], b["volume"]), "width": max(a["width"], b["width"]),
            "trading": a.get("status") in TRADING and b.get("status") in TRADING, "exact": False, "strikes": [lo, hi],
            "ticker": None}


def line_fair(ladder: Dict[float, dict], line: float, gap: float = GAP) -> Optional[dict]:
    """{'over': fair, 'under': fair} for a book line from an over-N ladder (push-aware for whole numbers)."""
    line = float(line)
    if line == int(line):                          # whole number: a push is possible
        hi, lo = ladder_point(ladder, line + 0.5, gap), ladder_point(ladder, line - 0.5, gap)
        if hi is None or lo is None:
            return None
        push = max(0.0, lo["p"] - hi["p"])
        common = {"push": push, "width": max(hi["width"], lo["width"]), "volume": min(hi["volume"], lo["volume"]),
                  "trading": hi["trading"] and lo["trading"], "exact": hi["exact"] and lo["exact"],
                  "strikes": sorted(set(lo["strikes"] + hi["strikes"]))}
        pair = [lo.get("ticker"), hi.get("ticker")]
        return {"over": {"p_mid": hi["p"], "p_low": hi["bid"], "p_high": hi["ask"],
                         "close": _close(hi.get("ticker"), push=pair), **common},
                "under": {"p_mid": 1 - lo["p"], "p_low": 1 - lo["ask"], "p_high": 1 - lo["bid"],
                          "close": _close(lo.get("ticker"), no=True, push=pair), **common}}
    q = ladder_point(ladder, line, gap)
    if q is None:
        return None
    common = {"push": 0.0, "width": q["width"], "volume": q["volume"], "trading": q["trading"],
              "exact": q["exact"], "strikes": q["strikes"]}
    return {"over": {"p_mid": q["p"], "p_low": q["bid"], "p_high": q["ask"], "close": _close(q.get("ticker")), **common},
            "under": {"p_mid": 1 - q["p"], "p_low": 1 - q["ask"], "p_high": 1 - q["bid"],
                      "close": _close(q.get("ticker"), no=True), **common}}


def _fair_american(p: float, push: float = 0.0) -> Optional[str]:
    lose = 1.0 - p - push
    if p <= 0 or lose <= 0:
        return None
    return format_american(decimal_to_american(1.0 + lose / p))


def _worst_price(p: float, bar: float, push: float = 0.0) -> Optional[str]:
    """Worst American price that still clears ``bar`` at probability p."""
    if not 0 < p < 1 or p + push >= 1:
        return None
    d = min_price_for_ev(p, bar, push)
    return format_american_at_least(d) if d > 1 else None


# ---------------------------------------------------------------------------
# ESPN games and DraftKings prices
# ---------------------------------------------------------------------------

def _short(team: dict) -> str:
    return team.get("shortDisplayName") or team.get("location") or team.get("abbreviation") or "?"


def espn_games(scoreboard: dict) -> List[dict]:
    """ESPN scoreboard events -> games with team dicts, kickoff and the book's close prices."""
    games = []
    for ev_ in scoreboard.get("events", []):
        comp = (ev_.get("competitions") or [{}])[0]
        teams = {c.get("homeAway"): c.get("team") or {} for c in comp.get("competitors", [])}
        st = (ev_.get("status") or comp.get("status") or {}).get("type") or {}
        odds = comp.get("odds") or []
        kick = _dt(ev_.get("date") or comp.get("date"))
        home, away = teams.get("home") or {}, teams.get("away") or {}
        block = espn.parse_odds_block(odds[0]) if odds else None
        games.append({"event_id": ev_.get("id"), "label": f"{_short(away)} @ {_short(home)}",
                      "start": ev_.get("date") or comp.get("date"), "kickoff": kick,
                      "et_date": kick.astimezone(_eastern()).date() if kick else None,
                      "state": st.get("state"), "home": home, "away": away,
                      "book": (block or {}).get("provider") or "DraftKings",
                      "prices": (block or {}).get("close") or {}})
    return games


def _book_p(price, other) -> Optional[float]:
    """The book's own no-vig chance of ``price`` from its two-way market (pushes aside); None without both."""
    try:
        a, b = 1.0 / american_to_decimal(price), 1.0 / american_to_decimal(other)
    except (OddsError, TypeError, ValueError, ZeroDivisionError):
        return None
    return a / (a + b)


def _row(game: dict, market: str, side: str, label: str, line: Optional[float], price, other, fair: dict,
         event: str, profile: dict, max_width: float, min_volume: float) -> Optional[dict]:
    """One priced line; ``other`` is the book's price on the other side, for the cross-check."""
    try:
        d = american_to_decimal(price)
        push = fair["push"]
        ev_mid, ev_low = ev(fair["p_mid"], d, push), ev(fair["p_low"], d, push)
    except (OddsError, TypeError, ValueError):
        return None
    bar = min_ev_for(profile, market)
    liq = liquid(fair["width"], fair["volume"], fair["trading"], max_width, min_volume)
    book = _book_p(price, other)
    gap = None if book is None or push >= 1 else fair["p_mid"] / (1.0 - push) - book
    suspect = gap is not None and abs(gap) > MAX_BOOK_GAP
    return {"game": game["label"], "event_id": game.get("event_id"), "start": game["start"], "market": market,
            "side": side, "label": label, "line": line, "book": game["book"], "price": format_american(price),
            "decimal": round(d, 4),
            "p_mid": round(fair["p_mid"], 4), "p_low": round(fair["p_low"], 4), "p_high": round(fair["p_high"], 4),
            "push": round(push, 4), "fair": _fair_american(fair["p_mid"], push),
            "ev_mid": round(ev_mid, 4), "ev_low": round(ev_low, 4), "min_ev": bar,
            "bet_only_at": _worst_price(fair["p_low"], bar, push),
            "kalshi_event": event, "strikes": fair["strikes"], "exact": fair["exact"], "close": fair.get("close"),
            "width": round(fair["width"], 4), "volume": round(fair["volume"]),
            "book_p": None if book is None else round(book, 4), "gap": None if gap is None else round(gap, 4),
            "suspect": suspect,
            "liquid": liq, "value": bool(liq and fair["exact"] and not suspect and ev_low >= bar)}


def _game_rows(game: dict, matched: Dict[str, dict], cfg: dict, profile: dict, max_width: float,
               min_volume: float) -> Tuple[List[dict], List[Tuple[str, str]]]:
    """Priced rows for one matched game, plus reasons for lines that could not be priced."""
    rows: List[dict] = []
    gaps: List[Tuple[str, str]] = []
    px, home, away = game["prices"], game["home"], game["away"]
    name = {"home": _short(home), "away": _short(away)}

    def add(*args):
        r = _row(game, *args, profile, max_width, min_volume)
        if r:
            rows.append(r)

    if "game" in matched:
        q = {}
        ms = [m for m in matched["game"]["markets"] if (m.get("yes_sub_title") or "").lower() not in ("tie", "draw")]
        side_of = sides_by_name([m.get("yes_sub_title") for m in ms], home, away)
        for m in ms:
            side = side_of.get(m.get("yes_sub_title"))
            if side and side not in q:
                q[side] = quote(m)
        f = moneyline_fair(q["home"], q["away"]) if len(q) == 2 else None
        if f is None:
            gaps.append(("moneyline", "Kalshi quote missing or one-sided"))
        else:
            for side, opp in (("home", "away"), ("away", "home")):
                add("moneyline", side, f"{name[side]} ML", None, px.get(f"ml_{side}"), px.get(f"ml_{opp}"),
                    f[side], matched["game"]["event_ticker"])
    if "spread" in matched and px.get("spread_home") not in (None, 0):
        ladders: Dict[str, Dict[float, dict]] = {"home": {}, "away": {}}
        team: Dict[str, str] = {}                  # ticker -> team in "<team> wins by over N"
        for m in matched["spread"]["markets"]:
            w = _WINS_BY.match(m.get("yes_sub_title") or "")
            if w:
                team[m["ticker"]] = w.group(1)
        side_of = sides_by_name(team.values(), home, away)
        for m in matched["spread"]["markets"]:
            q1, side = quote(m), side_of.get(team.get(m["ticker"]))
            if side and q1["strike"] is not None and q1["mid"] is not None:
                ladders[side][round(q1["strike"], 2)] = q1
        fav = "home" if px["spread_home"] < 0 else "away"
        dog = "away" if fav == "home" else "home"
        n = abs(px["spread_home"])
        f = line_fair(ladders[fav], n, cfg.get("gap_spread", GAP))
        if f is None:
            gaps.append(("spread", f"no Kalshi strike for {name[fav]} by {n:g} (gap {cfg.get('gap_spread', GAP):g})"))
        else:
            ev_t = matched["spread"]["event_ticker"]
            pf, pd = px.get(f"spread_price_{fav}"), px.get(f"spread_price_{dog}")
            add("spread", fav, f"{name[fav]} {-n:+g}", -n, pf, pd, f["over"], ev_t)
            add("spread", dog, f"{name[dog]} {n:+g}", n, pd, pf, f["under"], ev_t)
    if "total" in matched and px.get("total") is not None:
        ladder = {}
        for m in matched["total"]["markets"]:
            q1 = quote(m)
            if q1["strike"] is not None and q1["mid"] is not None:
                ladder[round(q1["strike"], 2)] = q1
        t = px["total"]
        f = line_fair(ladder, t, cfg.get("gap_total", GAP))
        if f is None:
            gaps.append(("total", f"no Kalshi strike for {t:g} (gap {cfg.get('gap_total', GAP):g})"))
        else:
            for side, opp in (("over", "under"), ("under", "over")):
                add("total", side, f"{side.title()} {t:g}", t, px.get(f"{side}_price"), px.get(f"{opp}_price"),
                    f[side], matched["total"]["event_ticker"])
    return rows, gaps


def flatten_markets(obj) -> List[dict]:
    """Markets from a list, {'markets': ...}, {series: [markets]} or nested events (offline JSON files)."""
    if isinstance(obj, list):
        return [m for x in obj for m in flatten_markets(x)]
    if isinstance(obj, dict):
        if "ticker" in obj and "event_ticker" in obj:
            return [obj]
        return [m for k, v in obj.items() if not str(k).startswith("_") for m in flatten_markets(v)]
    return []


def _league(league: str) -> dict:
    key = league.lower()
    if key not in LEAGUES:
        raise KeyError(f"unknown league {league!r}; known {sorted(LEAGUES)}")
    return LEAGUES[key]


def _miss(game: dict, market: str, reason: str) -> dict:
    return {"game": game["label"], "start": game["start"], "market": market, "reason": reason}


def scan_games(league: str, espn_scoreboard_json: dict, markets_by_series, profile: dict,
               now_iso: Optional[str] = None, window_h: float = WINDOW_H, max_width: float = MAX_WIDTH,
               min_volume: float = MIN_VOLUME) -> dict:
    """Every pregame DraftKings main line on the scoreboard priced against Kalshi (pure: no network).

    ``markets_by_series`` is {series: [markets]} or any shape ``flatten_markets`` reads.
    Returns rows (best ``ev_low`` first), the value rows, and unmatched games / lines with a reason.
    """
    cfg = _league(league)
    events = group_events(flatten_markets(markets_by_series), cfg)
    now = _dt(now_iso)
    rows: List[dict] = []
    unmatched: List[dict] = []
    games = espn_games(espn_scoreboard_json)
    pre = [g for g in games if g["state"] == "pre"]
    skipped = len(games) - len(pre)
    priced = [g for g in pre if any(g["prices"].get(k) is not None for k in ("ml_home", "spread_home", "total"))]
    found = {id(g): (m, w) for g, m, w in zip(priced, *assign_events(priced, events, window_h))}
    for g in pre:
        if id(g) not in found:
            unmatched.append(_miss(g, "all", f"no {g['book']} prices on ESPN"))
            continue
        matched, why = found[id(g)]
        if not matched:
            unmatched.append(_miss(g, "all", why["game"]))
            continue
        unmatched += [_miss(g, MARKET[k], why[k]) for k in KINDS if k not in matched]
        got, gaps = _game_rows(g, matched, cfg, profile, max_width, min_volume)
        for r in got:
            if now and g["kickoff"]:
                r["hours_to_start"] = round((g["kickoff"] - now).total_seconds() / 3600, 1)
        rows += got
        unmatched += [_miss(g, market, reason) for market, reason in gaps]
    rows.sort(key=lambda r: -r["ev_low"])
    return {"league": league.lower(), "as_of": now_iso, "rows": rows, "value": [r for r in rows if r["value"]],
            "unmatched": unmatched, "skipped_not_pregame": skipped,
            "rules": {"liquid": f"width <= {max_width:g} and volume >= {min_volume:g}",
                      "value": "liquid, exact Kalshi strikes, ev_low >= profile min_ev for the market, and the "
                               f"Kalshi mid within {100 * MAX_BOOK_GAP:g} points of the book's own no-vig price "
                               "(a wider gap is flagged suspect: check the game, the line and the news)",
                      "match": f"team names (partial names need an ESPN abbreviation in the ticker) and "
                               f"occurrence within ±{window_h:g} h of kickoff; one event per game"}}


def candidates(rows: Iterable[dict], sport: Optional[str] = None, conservative: bool = False) -> List[dict]:
    """Scan rows in the quiet-day / boost candidate format.  ``p_win`` is the Kalshi mid, or with
    ``conservative`` the side's ``p_low`` (the bid end of the band), the probability the scan's value
    rule and the TD board's boost prices use; ``p_mid`` and ``p_low`` ride along either way."""
    key, src = ("p_low", "Kalshi bid side") if conservative else ("p_mid", "Kalshi mid")
    return [{"label": r["label"], "game": r["game"], "sport": sport, "market": r["market"], "price": r["price"],
             "p_win": r[key], "p_mid": r["p_mid"], "p_low": r["p_low"], "p_push": r["push"], "book": r["book"],
             "start": r["start"],
             "fair_source": f"{src} {r['kalshi_event']}", "kalshi_vol": r["volume"],
             "exact_strike": r["exact"], "liquid": r["liquid"], "suspect": bool(r.get("suspect"))} for r in rows]


def lines_doc(scans: Sequence[dict], date: str) -> dict:
    """One day's scanned lines as a compact document for the standing record: every line, not only the
    picks.  Each row holds the morning price against the exchange; ``close`` (the value of that price
    at the book's own closing line), ``moved`` and ``res`` are filled in once the game is over.  A line
    seen in several scans is kept once, as first seen.  This is the data behind the slow-lines test:
    in Nov 2026 the value at the close rose with ``ev_mid`` in every bucket."""
    rows: List[dict] = []
    seen = set()
    for scan in scans:
        for r in scan.get("rows") or []:
            key = (scan.get("league"), r["game"], r["start"], r["market"], r["side"], r["line"])
            if key in seen:
                continue
            seen.add(key)
            rows.append({"lg": scan.get("league"), "game": r["game"], "start": r["start"], "market": r["market"],
                         "side": r["side"], "label": r["label"], "line": r["line"], "price": r["price"],
                         "p_mid": r["p_mid"], "p_low": r["p_low"], "ev_mid": r["ev_mid"], "liquid": bool(r["liquid"]),
                         "exact": bool(r["exact"]), "suspect": bool(r.get("suspect")), "hrs": r.get("hours_to_start"),
                         "gap": r.get("gap"), "close": None, "moved": None, "res": None})
    return {"date": date, "source": "morning scan: the book's main lines vs the exchange; close = value of the morning "
                                    "price at the book's own closing line", "n": len(rows), "rows": rows}


# ---------------------------------------------------------------------------
# network wrappers
# ---------------------------------------------------------------------------

def scoreboard_url(league: str, yyyymmdd: str) -> str:
    return espn.scoreboard_url(league, yyyymmdd) + _league(league).get("espn_query", "&limit=300")


def _espn_get(url: str, fetch: Optional[Callable] = None, sleep: Optional[Callable[[float], None]] = None,
              tries: int = 3) -> dict:
    fetch, sleep = fetch or fetch_json, sleep or time.sleep
    for i in range(tries):
        try:
            return fetch(url, timeout=30)[0]
        except FetchError:
            if i == tries - 1:
                raise
            sleep(3.0 * (i + 1))                      # transient TLS / network drops
    raise FetchError(url)  # not reached


def scan(league: str, date: str, profile: dict, fetch: Optional[Callable] = None,
         sleep: Optional[Callable[[float], None]] = None, now_iso: Optional[str] = None, **kw) -> dict:
    """Fetch the ESPN scoreboard and every open market of the league's three series, then ``scan_games``.

    No date-code filter: open markets of all dates are pulled and matched by teams and time.
    """
    cfg = _league(league)
    sb = _espn_get(scoreboard_url(league, date), fetch, sleep)
    ms: List[dict] = []
    for kind in KINDS:
        ms += api.markets(series=cfg[kind], status="open", fetch=fetch, sleep=sleep)
    now_iso = now_iso or datetime.now(timezone.utc).isoformat(timespec="seconds")
    out = scan_games(league, sb, ms, profile, now_iso, **kw)
    out["sources"] = {"espn": scoreboard_url(league, date), "kalshi_series": [cfg[k] for k in KINDS],
                      "kalshi_markets": len(ms)}
    return out


# ---------------------------------------------------------------------------
# anytime touchdown board
# ---------------------------------------------------------------------------

_RUNG = re.compile(r":\s*(\d+)\+\s*$")


def td_rung(m: dict) -> Optional[int]:
    """Touchdowns needed: 1 for 'Bryce Young: 1+' (floor_strike 0.5, ticker ...-1)."""
    r = _RUNG.search(m.get("yes_sub_title") or "")
    if r:
        return int(r.group(1))
    fs = _f(m.get("floor_strike"))
    if fs is not None:
        return int(round(fs + 0.5))
    tail = str(m.get("ticker") or "").rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else None


def _td_team(m: dict) -> Optional[str]:
    """Best effort: the player code in 'KXNFLTD-26OCT18CARPHI-CARBYOUNG9-1' is his team (CAR), his
    initial (B) and his name.  NFL codes have 2-3 letters and the event key is both teams' codes,
    so the team is the prefix that leaves a 2-3 letter opponent in the key and is followed by the
    player's initial: George Pickens in DALGB is DAL (not DALG), Noah Fant in NONYG is NO."""
    _, key = date_code(m.get("event_ticker") or "")
    parts = str(m.get("ticker") or "").split("-")
    code = parts[2] if len(parts) > 3 else ""
    name = (m.get("yes_sub_title") or m.get("title") or "").split(":")[0]
    initial = re.sub(r"[^A-Z]", "", unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().upper())[:1]
    for n in (3, 2):
        t = code[:n]
        other = key[n:] if key.startswith(t) else key[:-n] if key.endswith(t) else ""
        if len(code) > n and 2 <= len(other) <= 3 and code[n:].startswith(initial):
            return t
    return None


def _td_game(m: dict) -> str:
    teams = rules_teams(m.get("rules_primary"))
    return " vs ".join(teams) if teams else date_code(m.get("event_ticker") or "")[1]


def td_markets_on(markets: Iterable[dict], yyyymmdd: str, cutoff_h: float = DAY_CUTOFF_H) -> List[dict]:
    """Markets whose occurrence falls on that Eastern betting day (runs to ``cutoff_h`` AM next day)."""
    day = datetime.strptime(str(yyyymmdd).replace("-", ""), "%Y%m%d").date()
    return [m for m in markets
            if betting_day(m.get("occurrence_datetime") or m.get("expected_expiration_time"), cutoff_h) == day]


def _boosted_at(p: float, boost: float, bar: float, floor_d: Optional[float]) -> str:
    """Worst original price worth a profit boost, never shorter than the token's minimum odds."""
    d = min_base_decimal(p, boost, bar)
    return format_american_at_least(max(d, floor_d) if floor_d else d)


def td_board(td_markets: Iterable[dict], profile: dict, boosts: Sequence[float] = (0.25, 0.5),
             max_width: float = MAX_WIDTH, min_volume: float = MIN_VOLUME,
             min_price: Optional[float] = MIN_PRICE) -> dict:
    """Anytime-TD fair prices from the 1+ rung of each KXNFLTD player ladder.

    ``bet_only_at`` is the worst price that clears the profile's prop bar at ``p_low`` (the bid);
    ``boosted[b]`` is the worst ORIGINAL price that clears it after a profit boost b
    (``boost.min_base_decimal``: D = 1 + (d - 1)(1 + b)  =>  d = 1 + (D_min - 1) / (1 + b)).
    Boost tokens need ``min_price`` or longer (DK/FD: -200), so a shorter number shows as -200:
    from there on the price clears the bar and the token applies.  None drops the floor.
    """
    bar = min_ev_for(profile, "prop")
    floor_d = parse_price(min_price) if min_price is not None else None       # American or decimal
    rows: List[dict] = []
    skipped = 0
    for m in td_markets:
        if td_rung(m) != 1:
            continue
        q = quote(m)
        if q["mid"] is None:
            skipped += 1
            continue
        p, lo = q["mid"], q["bid"]
        d_min = min_price_for_ev(lo, bar) if 0 < lo < 1 else None
        sub = q["sub_title"] or q["title"] or ""
        rows.append({
            "player": sub.split(":")[0].strip(), "team": _td_team(m), "game": _td_game(m),
            "event_ticker": q["event_ticker"], "ticker": q["ticker"], "occurrence": q["occurrence"],
            "p_mid": round(p, 4), "p_low": round(lo, 4), "bid": q["bid"], "ask": q["ask"], "width": round(q["width"], 4),
            "volume": round(q["volume"]), "status": q["status"],
            "liquid": liquid(q["width"], q["volume"], q["status"] in TRADING, max_width, min_volume),
            "fair": _fair_american(p),
            "bet_only_at": format_american_at_least(d_min) if d_min else None,
            "boosted": {f"{100 * b:g}%": _boosted_at(lo, b, bar, floor_d) if d_min else None for b in boosts},
        })
    rows.sort(key=lambda r: (r["occurrence"] or "", r["game"], -r["p_mid"], r["player"]))
    floor = ("" if floor_d is None else
             f"; never shorter than {format_american(decimal_to_american(floor_d))}, the token's minimum odds")
    return {"min_ev": bar, "boosts": list(boosts), "rows": rows, "skipped_no_quote": skipped,
            "rules": {"liquid": f"width <= {max_width:g} and volume >= {min_volume:g}",
                      "bet_only_at": "worst price with EV >= min_ev at p_low (the Kalshi bid)",
                      "boosted": f"worst original price with EV >= min_ev at p_low after the boost{floor}"}}


def td_board_live(date: str, profile: Optional[dict] = None, boosts: Sequence[float] = (0.25, 0.5),
                  fetch: Optional[Callable] = None, sleep: Optional[Callable[[float], None]] = None, **kw) -> dict:
    """Fetch every open KXNFLTD market and board the games on that Eastern date (YYYYMMDD).

    ``kw`` (max_width, min_volume) passes to ``td_board``.
    """
    if profile is None:
        from .profile import load_profile
        profile = load_profile()
    ms = api.markets(series=TD_SERIES, status="open", fetch=fetch, sleep=sleep)
    out = td_board(td_markets_on(ms, date), profile, boosts, **kw)
    out.update({"date": date, "kalshi_markets": len(ms),
                "as_of": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    return out


def closing_price(tickers: Sequence[str], before_iso: str, fetch: Optional[Callable] = None,
                  sleep: Optional[Callable[[float], None]] = None) -> dict:
    """The closing fair price of a pick: Kalshi's last trade before ``before_iso`` (the start) in each market.

    A ticker stands for its YES side; ``TICKER:no`` takes the NO side (1 - YES), e.g. the under of an
    ``Over x`` total market. Several tickers are a parlay's legs, priced as independent (their product),
    which is a fair approximation across different games and not for same-game legs. Kalshi's trade
    history is public, so this works the morning after, when the game prices are gone.
    """
    start = _dt(before_iso)
    if start is None:
        raise ValueError("before must be an ISO time, e.g. 2026-11-19T00:30Z (the game start)")
    legs, p = [], 1.0
    for t in tickers:
        ticker, _, side = str(t).partition(":")
        side = (side or "yes").lower()
        if side not in ("yes", "no"):
            raise ValueError(f"{t}: the side after ':' must be yes or no")
        tr = api.last_trade(ticker, start.timestamp(), fetch=fetch, sleep=sleep)
        yes = _f(tr.get("yes_price_dollars")) if tr else None
        if yes is None or not 0 < yes < 1:
            legs.append({"ticker": ticker, "side": side, "p_close": None,
                         "reason": "no trade before the start" if not tr else "no usable price"})
            p = None
            continue
        q = yes if side == "yes" else 1.0 - yes
        legs.append({"ticker": ticker, "side": side, "p_close": round(q, 4), "traded_at": tr.get("created_time")})
        if p is not None:
            p *= q
    out = {"before": start.isoformat().replace("+00:00", "Z"), "legs": legs, "p_close": None}
    if p is not None and 0 < p < 1:
        out.update({"p_close": round(p, 4), "fair_decimal": round(1.0 / p, 4), "fair_american": _fair_american(p),
                    "other_decimal": round(1.0 / (1.0 - p), 4)})
    return out
