"""A book's own prices against the sharp price: candidates for the boost and quiet-day tools.

The exchange scan prices DraftKings' lines, the only book ESPN carries.  A FanDuel token, or a second
opinion on any line, needs that book's own price (The Odds API) and, where it exists, Pinnacle's
no-vig price at the same line.

The fair chance of a bet, as the daily card uses it:
  * both sharp prices exist: the LOWER of the Kalshi mid and Pinnacle's power no-vig price.  Picking
    the best of many noisy fair prices overstates the edge; the lower of two brings that bias to
    about zero;
  * Kalshi alone: its cautious (bid) end, ``p_low``;
  * Pinnacle alone (a sport the exchange does not list, e.g. college basketball): its no-vig price.

Each candidate carries ``p_low`` and the flags the screens read: ``liquid`` / ``exact_strike`` are
true when the Kalshi quote is, or when a same-line Pinnacle price backs it; ``suspect`` comes from the
scan (exchange more than 5 points from DraftKings' own no-vig price).

Only the same bet at the same number is compared: a book hanging -11.5 where the scan priced -10.5
is counted as missing, never interpolated.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .kalshi import _dt, _name_score, norm
from .odds import OddsError, devig_american

SHARP = "pinnacle"
BOOK_TITLES = {"draftkings": "DraftKings", "fanduel": "FanDuel", "betmgm": "BetMGM", "espnbet": "ESPN BET",
               "williamhill_us": "Caesars", "fanatics": "Fanatics", "pinnacle": "Pinnacle"}
MARKET_KEYS = {"moneyline": "h2h", "spread": "spreads", "total": "totals"}
MAX_START_GAP_H = 24.0       # a scan game and an Odds API event are one game only within a day of each other


def _fit(full: str, short: str) -> float:
    """How well a scan team name ('Jazz', 'San José St', 'Miami OH') fits an Odds API name ('Utah Jazz',
    'San José State Spartans', 'Miami (OH) RedHawks'): 100 the same, else the share of the full name it
    covers when it is its first words (colleges) or its last (pro nicknames); 0 otherwise."""
    f, s = norm(full), norm(short)
    if not f or not s:
        return 0.0
    if f == s:
        return 100.0
    if f.startswith(s + " ") or f.endswith(" " + s):
        return 99.0 * len(s) / len(f)
    return _name_score(f, s) / 2.0 if f.startswith(s) else 0.0


def match_team(full: str, a: str, b: str) -> Optional[int]:
    """Which of a game's two scan names the Odds API name ``full`` is: 0, 1 or None when neither fits
    or both fit equally ('Kansas State Wildcats' is not 'Kansas' when the game is Kansas @ Oklahoma St
    ... unless the other side fits worse; the longer fit wins: 'Miami (OH) RedHawks' is 'Miami OH')."""
    fa, fb = _fit(full, a), _fit(full, b)
    if max(fa, fb) <= 0 or fa == fb:
        return None
    best, name = (fa, a) if fa > fb else (fb, b)
    f, s = norm(full), norm(name)
    # the words after a college's name must not start another school: 'kansas state ...' is not 'kansas'
    rest = f[len(s):].split() if f.startswith(s + " ") else []
    if rest and rest[0] in ("state", "tech", "a", "southern", "central", "international"):
        return None
    return 0 if fa > fb else 1


def _events(odds_rows: Iterable[dict]) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for r in odds_rows:
        if r.get("price") is None:
            continue
        e = out.setdefault(str(r.get("event_id")), {"home": r.get("home"), "away": r.get("away"),
                                                    "start": r.get("commence_time"), "prices": {}})
        e["prices"][(r.get("book"), r.get("market"), r.get("name"), r.get("point"))] = r["price"]
    return out


def _same(a: Optional[float], b: Optional[float]) -> bool:
    return (a is None and b is None) or (a is not None and b is not None and abs(float(a) - float(b)) < 1e-9)


def _quote(ev: dict, book: str, market: str, name: str, point: Optional[float]):
    """The book's price for one selection, or None: same market, same name, same number."""
    for (b, m, n, p), price in ev["prices"].items():
        if b == book and m == market and n == name and _same(p, point):
            return price
    return None


def _other(ev: dict, market: str, name: str, point: Optional[float]) -> Tuple[Optional[str], Optional[float]]:
    """The other side of a two-way market: (name, point)."""
    if market == "totals":
        return ("Under" if name == "Over" else "Over"), point
    other = ev["away"] if name == ev["home"] else ev["home"]
    return other, (None if point is None else -float(point))


def sharp_prob(ev: dict, market: str, name: str, point: Optional[float], sharp: str = SHARP) -> Optional[float]:
    """The sharp book's power no-vig chance of a selection at the same number, or None without both sides."""
    o_name, o_point = _other(ev, market, name, point)
    a, b = _quote(ev, sharp, market, name, point), _quote(ev, sharp, market, o_name, o_point)
    if a is None or b is None:
        return None
    try:
        return devig_american([a, b], "power")[0]
    except (OddsError, ValueError, ZeroDivisionError):
        return None


def _find_event(game: str, start, events: Dict[str, dict]) -> Optional[Tuple[dict, Dict[str, str]]]:
    """The Odds API event of a scan game 'Away @ Home', with {side: full name}; None when not exactly one fits."""
    teams = [t.strip() for t in str(game).split(" @ ")]
    if len(teams) != 2:
        return None
    away, home = teams
    kick = _dt(start)
    hits = []
    for ev in events.values():
        ia, ih = match_team(ev["away"] or "", away, home), match_team(ev["home"] or "", away, home)
        if ia != 0 or ih != 1:
            continue
        when = _dt(ev["start"])
        if kick and when and abs((when - kick).total_seconds()) > MAX_START_GAP_H * 3600:
            continue
        hits.append(ev)
    return (hits[0], {"away": hits[0]["away"], "home": hits[0]["home"]}) if len(hits) == 1 else None


def _title(book: str) -> str:
    return BOOK_TITLES.get(str(book).lower(), str(book))


def book_candidates(scan_rows: Sequence[dict], odds_rows: Iterable[dict], book: str, sport: Optional[str] = None,
                    sharp: str = SHARP) -> dict:
    """Scan rows re-priced at ``book``'s own prices, with the fair chance of the module docstring.

    ``scan_rows``: rows of ``kalshi.scan_games`` (any book's lines: only the game, the bet and the
    exchange prices are used).  ``odds_rows``: ``odds_api.normalize`` rows holding ``book`` and, where
    available, ``sharp``.  Returns {candidates, missing (scan rows without the book's price at the same
    number), scan_rows, unmatched_games}.
    """
    events = _events(odds_rows)
    found: Dict[tuple, Optional[Tuple[dict, Dict[str, str]]]] = {}
    cands: List[dict] = []
    missing = 0
    unmatched: List[str] = []
    for r in scan_rows:
        key = (r["game"], r["start"])
        if key not in found:
            found[key] = _find_event(r["game"], r["start"], events)
            if found[key] is None:
                unmatched.append(r["game"])
        hit = found[key]
        market = MARKET_KEYS.get(r["market"])
        if hit is None or market is None:
            missing += 1
            continue
        ev, names = hit
        name = r["side"].title() if market == "totals" else names.get(r["side"])
        point = None if market == "h2h" else r["line"]
        price = _quote(ev, book, market, name, point) if name else None
        if price is None:
            missing += 1
            continue
        pin = sharp_prob(ev, market, name, point, sharp)
        p_win = min(r["p_mid"], pin) if pin is not None else r["p_low"]
        p_low = min(r["p_low"], pin) if pin is not None else r["p_low"]
        c = {"label": f"{r['label']} ({r['game']})", "p_win": round(p_win, 4), "p_low": round(p_low, 4), "price": price,
             "market": r["market"], "game": r["game"], "sport": sport.upper() if sport else None, "start": r["start"],
             "book": _title(book), "p_kalshi": r["p_mid"], "p_pin": None if pin is None else round(pin, 4),
             "kalshi_event": r.get("kalshi_event"), "line": r.get("line"),
             "liquid": bool(r.get("liquid") or pin is not None), "exact_strike": bool(r.get("exact") or pin is not None),
             "suspect": bool(r.get("suspect"))}
        if r.get("push"):
            c["p_push"] = r["push"]
        cands.append(c)
    return {"book": _title(book), "candidates": cands, "missing": missing, "scan_rows": len(scan_rows),
            "unmatched_games": unmatched}


def sharp_candidates(odds_rows: Iterable[dict], book: str, sport: Optional[str] = None, sharp: str = SHARP) -> List[dict]:
    """Every two-way line where ``book`` and the sharp book quote the same number, priced off the sharp
    book's power no-vig chance alone: for sports the exchange does not list (college basketball)."""
    out: List[dict] = []
    for ev in _events(odds_rows).values():
        game = f"{ev['away']} @ {ev['home']}"
        for (b, market, name, point), price in sorted(ev["prices"].items(), key=lambda kv: (kv[0][1], str(kv[0][2]), kv[0][3] or 0)):
            if b != book or market not in MARKET_KEYS.values():
                continue
            pin = sharp_prob(ev, market, name, point, sharp)
            if pin is None:
                continue
            kind = {v: k for k, v in MARKET_KEYS.items()}[market]
            what = f"{name} ML" if market == "h2h" else (f"{name} {point:g}" if market == "totals" else f"{name} {point:+g}")
            out.append({"label": f"{what} ({game})", "p_win": round(pin, 4), "p_low": round(pin, 4), "price": price,
                        "market": kind, "game": game, "sport": sport.upper() if sport else None, "start": ev["start"],
                        "book": _title(book), "p_kalshi": None, "p_pin": round(pin, 4), "kalshi_event": None,
                        "line": point, "liquid": True, "exact_strike": True, "suspect": False})
    return out
