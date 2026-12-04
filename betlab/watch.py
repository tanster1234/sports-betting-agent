"""Line watch: how long does a book's line stay better than the sharp price, and what is it worth?

A measuring tool, not a betting tool.  The daily scan looks once, in the morning; this takes a
snapshot of every DraftKings main line against the Kalshi exchange every few minutes and answers the
one question that decides whether speed can beat the book: *how long does a wrong line stay wrong?*

* A **snapshot** keeps every scanned line (``kalshi.scan_games`` rows, compacted), with ESPN's id of
  its game and the Kalshi market(s) its final price will come from.  A game is its ESPN id, so a
  corrected start time does not make a new game of it.
* A line **qualifies** when its sharp price is clean (liquid, on an exact strike) and the book's price
  is at least ``MIN_EDGE`` (1%) better than the sharp mid.
* An **episode** is a run of snapshots in which a line qualifies.  It ends when the book moves its
  price, the sharp price moves, the book changes its number or takes the line down, or the game
  starts.  A snapshot whose scan of that league failed, or in which the line's sharp quote is thin,
  says nothing: it ends nothing and adds nothing.  ``seen_min`` (first to last sighting) is the least
  the line lasted, ``upper_min`` (first sighting to the snapshot that found it gone) the most.
* An episode is **counted** from the first snapshot in which the line qualifies within 5 points of the
  book's own no-vig price (``kalshi.MAX_BOOK_GAP``); once begun it runs on however large the edge
  grows, because the line that falls furthest behind is the slowest one, not a finished one.  While a
  line qualifies only further off than that, a wrong match or a stale feed is likelier than a slow
  book: that run is ``far``.  A line that never comes within range is listed with its final price and
  kept out of every count.
* **Still there after N minutes** is judged on the lines first seen at least N minutes before their
  game: still there if seen at the N-minute check (a sighting up to ``EARLY_MIN`` early counts), gone
  if a snapshot found them gone first, left out if neither has happened yet.
* The **final price** of a line is the exchange's last trade before the start in the exact market of
  that line, built as its mid was: a moneyline normalised over the two teams' markets, the push of a
  whole-number line read from the two strikes around it.  If the game left the pregame board before
  its listed start (it may have begun early), the trade must also be from before its last sighting,
  and if that was more than ``EARLY_EXIT_MIN`` minutes before the listed start (lines pulled for good,
  a postponement) there is no final price.  Nor is there one when the trade was made before the line
  was first seen or more than ``FRESH_H`` hours before the start, or when the trades one price is
  built from are more than ``PAIR_MIN`` minutes apart.  Only the first counted episode of a line is
  valued: a bettor takes a line once.
* A final price that cannot be fetched is asked for again on later runs, behind the lines that have
  not failed, and recorded as missing ``GIVE_UP_H`` hours after the start.  The report counts the
  lines whose game has started and that still have no answer: that is how a stall shows.
* Two lines of one game share its news, so every game counts once (the mean of its lines) in both
  averages and in the t-statistic.

The verdict uses the advice review's thresholds, fixed before any data came in (``review.py``):
``collecting`` until 30 games have a final price; then ``proven`` when the lines were worth at least
+2% at the final price with t >= 2 (worth building alerts), ``stopped`` when t <= -1 (the book was not
slow), ``watch`` when the average is under +2%.  ``delayed`` re-prices each line at the first
snapshot at least ``DELAY_MIN`` minutes after its first sighting: what a person acting on an alert
would have got.
"""

from __future__ import annotations

import gzip
import json
import re
import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence

from . import kalshi as K
from .fetch import kalshi as api
from .odds import american_to_decimal, ev
from .review import EDGE_BAR, MIN_CLOSES, _mean_t

MIN_EDGE = 0.01                     # the book's price is at least this much better than the sharp mid
DELAY_MIN = 10                      # an alert is acted on at the first snapshot at least this many minutes later
SURVIVAL = (15, 30, 60, 120, 240)   # "still there after N minutes"
EARLY_MIN = 5                       # a sighting up to this many minutes before a mark counts as that mark's check
LEAGUES = ("nfl", "ncaaf", "nba", "nhl")
MAX_CLOSES = 60                     # final prices fetched in one run (two-second pacing per call)
FRESH_H = 3.0                       # a final price is a trade made in the last 3 hours before the start
PAIR_MIN = 30                       # trades that one price is built from are at most this many minutes apart
EARLY_EXIT_MIN = 60                 # a game gone from the board longer than this before its listed start: no final price
MAX_FAILS = 2                       # failed fetches that end one run: the exchange is not answering
GIVE_UP_H = 24.0                    # still failing this long after the start: recorded as missing
ROW_KEYS = ("game", "start", "market", "side", "label", "line", "price", "p_mid", "p_low", "push", "ev_mid", "book_p")
CAVEAT = ("Prices are DraftKings' as ESPN shows them, which can trail the app by a few minutes: a line seen in "
          "one snapshot only may never have been there to bet.")
RULE = (f"A line counts from the first snapshot in which its sharp price is liquid, on an exact strike and within "
        f"{100 * K.MAX_BOOK_GAP:g} points of the book's own no-vig price, with the book's price at least "
        f"{MIN_EDGE:.0%} better than it; it stays counted while that edge holds, however large it grows, and a "
        f"snapshot with a thin sharp quote or a failed scan is no news either way. Each game counts once. The "
        f"final price is the exchange's last trade before the start (and before the game's last sighting, if it "
        f"left the board early), built the way the sharp price was. There is none when that trade was made before "
        f"the line was first seen or more than {FRESH_H:g} hours before the start, when the two markets a price "
        f"is built from last traded more than {PAIR_MIN} minutes apart, or when the game left the board more than "
        f"{EARLY_EXIT_MIN} minutes before its listed start. Verdict after {MIN_CLOSES} games with a final price: "
        f"proven at {EDGE_BAR:+.0%} or better with t >= 2, stopped at t <= -1, otherwise watch or keep collecting.")


# ---------------------------------------------------------------------------
# time
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _t(iso) -> Optional[datetime]:
    if not iso:
        return None
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _minutes(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 60.0


def et_dates(now: datetime, days: int = 2) -> List[str]:
    """Today and the following days on the Eastern calendar, as ESPN scoreboard dates (YYYYMMDD)."""
    today = now.astimezone(K._eastern()).date()
    return [(today + timedelta(days=i)).strftime("%Y%m%d") for i in range(days)]


# ---------------------------------------------------------------------------
# snapshots
# ---------------------------------------------------------------------------

def snapshot(scans: Sequence[dict], ts: str, errors: Optional[Dict[str, str]] = None,
             leagues: Optional[Sequence[str]] = None) -> dict:
    """Every line of the scans as one compact record.  ``leagues`` are the leagues scanned without an
    error (default: those of the scans); a line seen in two scans is kept once, as first seen."""
    errors = dict(errors or {})
    rows: List[dict] = []
    seen = set()
    found: List[str] = []
    for scan in scans:
        lg = scan.get("league")
        if lg not in found:
            found.append(lg)
        for r in scan.get("rows") or []:
            close = r.get("close") or {}
            row = {"lg": lg, "eid": r.get("event_id"), **{k: r.get(k) for k in ROW_KEYS},
                   "liquid": bool(r.get("liquid")), "exact": bool(r.get("exact")), "suspect": bool(r.get("suspect")),
                   "tk": close.get("win"), "tkp": close.get("push"), "tko": close.get("other")}
            key = line_key(row)
            if key in seen:
                continue
            seen.add(key)
            rows.append(row)
    ok = [lg for lg in (found if leagues is None else leagues) if lg not in errors]
    return {"ts": ts, "leagues": ok, "errors": errors, "rows": rows}


def write_snapshot(data_dir, snap: dict) -> Path:
    """``<data>/snapshots/YYYY-MM-DD/HHMMSSZ.json.gz`` (UTC), one small file per snapshot."""
    t = _t(snap["ts"])
    folder = Path(data_dir) / "snapshots" / t.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (t.strftime("%H%M%S") + "Z.json.gz")
    with open(path, "wb") as f, gzip.GzipFile(fileobj=f, mode="wb", mtime=0) as g:
        g.write(json.dumps(snap, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    return path


def read_snapshots(data_dir) -> List[dict]:
    """Every stored snapshot, oldest first.  A file that cannot be read is skipped."""
    out = []
    for path in sorted(Path(data_dir).glob("snapshots/*/*.json.gz")):
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                out.append(json.load(f))
        except (OSError, EOFError, ValueError):
            continue
    return sorted(out, key=lambda s: s["ts"])


# ---------------------------------------------------------------------------
# which lines count, and how long they lasted
# ---------------------------------------------------------------------------

def game_key(r: dict) -> str:
    """One game for as long as it is watched: ESPN's event id, which survives a corrected start time.
    A row without one (hand-made) falls back to the label and the start."""
    return f"{r['lg']}|{r['eid']}" if r.get("eid") else f"{r['lg']}|{r['game']}|{r['start']}"


def line_key(r: dict) -> str:
    return f"{game_key(r)}|{r['market']}|{r['side']}|{r['line']}"


def clean(r: dict) -> bool:
    """The sharp price of this line is a real quote: liquid and on an exact strike."""
    return bool(r.get("liquid") and r.get("exact"))


def far(r: dict) -> bool:
    """The sharp price is over ``kalshi.MAX_BOOK_GAP`` (5 points) from the book's own no-vig price.  On a
    line not yet counted that is likelier a wrong match or a stale feed than a slow book; on a line already
    counted it is the edge having grown."""
    return bool(r.get("suspect"))


def qualifies(r: dict, min_edge: float = MIN_EDGE) -> bool:
    """The book's price is at least ``min_edge`` better than a clean sharp price."""
    return clean(r) and r.get("ev_mid") is not None and r["ev_mid"] >= min_edge


def _why(last: dict, r: Optional[dict], siblings: set) -> str:
    """Why a line stopped qualifying: ``r`` is its row, with a clean sharp price, in the snapshot that found
    it gone (None: no row)."""
    if r is None:
        return "line moved" if (game_key(last), last["market"], last["side"]) in siblings else "taken down"
    book = american_to_decimal(r["price"]) < american_to_decimal(last["price"]) - 1e-9
    sharp = r["p_mid"] < last["p_mid"] - 1e-9
    if book and sharp:
        return "both moved"
    return "book moved" if book else "sharp moved"


def episodes(snaps: Iterable[dict], min_edge: float = MIN_EDGE) -> List[dict]:
    """Every run of consecutive snapshots in which a line qualified, in order of first sighting.

    An episode that begins on a row far from the book's own price is ``far``; if the line then comes within
    range, the far episode ends there and a counted one begins.  One that begins within range keeps running
    however large its edge grows.  ``nth`` numbers a line's far and counted episodes separately.  A snapshot
    in which the line's sharp quote is thin, like one whose scan of the league failed, is no news: it ends
    nothing and adds nothing.  A game's ``start`` is the one its latest snapshot gives (starts get
    corrected).  ``cutoff`` is the last moment its price is known to be a pregame price: the start, or the
    game's last sighting when a later snapshot found it gone from the pregame board before that start (it
    may have begun early)."""
    out: List[dict] = []
    running: Dict[str, dict] = {}
    last_row: Dict[str, dict] = {}
    count: Dict[tuple, int] = {}
    games: Dict[str, dict] = {}                 # game key -> league, latest start, last sighting, first found gone

    def finish(e: dict, when: datetime, reason: str) -> None:
        e.update({"end": _iso(when), "upper_min": round(_minutes(_t(e["first"]), when)), "reason": reason})

    for s in sorted(snaps, key=lambda x: x["ts"]):
        ts = _t(s["ts"])
        scanned = set(s.get("leagues") or [])
        rows = {line_key(r): r for r in s.get("rows") or []}
        siblings = {(game_key(r), r["market"], r["side"]) for r in rows.values()}
        for r in rows.values():
            games[game_key(r)] = {"lg": r["lg"], "start": r["start"], "seen": s["ts"], "gone": None}
        for g in games.values():
            if g["gone"] is None and g["seen"] != s["ts"] and g["lg"] in scanned:
                g["gone"] = s["ts"]
        for key, e in list(running.items()):
            start = _t(games[e["gkey"]]["start"])
            r = rows.get(key)
            if start is not None and ts >= start:
                finish(e, max(start, _t(e["last"])), "game started")
            elif e["lg"] not in scanned or (r is not None and (not clean(r) or r.get("ev_mid") is None)):
                continue                                    # a failed scan or a thin sharp quote: no news either way
            elif r is not None and qualifies(r, min_edge) and e["far"] and not far(r):
                finish(e, ts, "came into range")            # a counted episode begins below, at this snapshot
            elif r is not None and qualifies(r, min_edge):
                last_row[key] = r
                e["last"], e["n_seen"] = s["ts"], e["n_seen"] + 1
                e["later"].append({"min": round(_minutes(_t(e["first"]), ts)), "price": r["price"], "ev": r["ev_mid"]})
                continue
            else:
                finish(e, ts, _why(last_row[key], r, siblings))
            del running[key]
        for key, r in rows.items():
            start = _t(r["start"])
            if key in running or not qualifies(r, min_edge) or (start is not None and ts >= start):
                continue
            kind = (key, far(r))
            count[kind] = count.get(kind, 0) + 1
            e = {"key": key, "gkey": game_key(r), "lg": r["lg"], "game": r["game"], "start": r["start"],
                 "cutoff": r["start"], "market": r["market"], "side": r["side"], "label": r["label"], "line": r["line"],
                 "far": far(r), "nth": count[kind], "first": s["ts"], "last": s["ts"], "end": None, "seen_min": 0,
                 "upper_min": None, "n_seen": 1, "price": r["price"], "p_mid": r["p_mid"], "ev": r["ev_mid"], "hrs": None,
                 "reason": None, "later": [], "tk": r.get("tk"), "tkp": r.get("tkp"), "tko": r.get("tko")}
            running[key], last_row[key] = e, r
            out.append(e)
    for e in out:
        g = games[e["gkey"]]
        start = _t(g["start"])
        left_early = g["gone"] is not None and start is not None and _t(g["gone"]) < start
        e["start"], e["cutoff"] = g["start"], g["seen"] if left_early else g["start"]
        e["hrs"] = None if start is None else round(_minutes(_t(e["first"]), start) / 60.0, 1)
        e["seen_min"] = round(_minutes(_t(e["first"]), _t(e["last"])))
    return out


def found_gone(e: dict) -> bool:
    """A snapshot found the line gone, as against still there when the data ends or cut short by its game."""
    return e["reason"] not in (None, "game started")


def delayed_price(e: dict, minutes: float = DELAY_MIN) -> Optional[str]:
    """The book's price at the first later sighting at least ``minutes`` after the first, or None: gone."""
    return next((x["price"] for x in e["later"] if x["min"] >= minutes), None)


# ---------------------------------------------------------------------------
# the final price
# ---------------------------------------------------------------------------

_FRACTION = re.compile(r"\.\d+")


def _trade_time(tr: dict) -> Optional[datetime]:
    """When a trade was made.  The exchange gives microseconds, which not every Python reads; whole seconds do."""
    return _t(_FRACTION.sub("", str(tr.get("created_time") or "")))


def fetch_close(e: dict, fetch: Optional[Callable] = None, sleep: Optional[Callable[[float], None]] = None) -> dict:
    """The exchange's last trade before the cut-off for this exact line: ``{p, push, at}``, or
    ``{p: None, reason}`` when there is no market, no trade, or only a stale one.

    The price is built the way the line's mid was: a moneyline is normalised over the two teams' markets,
    a whole-number line takes its push from the two strikes around it.  Every trade used has to be news,
    made since the line was first seen and in the last ``FRESH_H`` hours before the start (the start, not
    the cut-off).  The trades one price is built from have to be within ``PAIR_MIN`` minutes of each other,
    or they describe different moments.  And a game that left the board more than ``EARLY_EXIT_MIN`` minutes
    before its listed start (lines pulled for good, a postponement) has no final price at all: the last
    trade while it was listed is the price of that moment, not a closing price."""
    if not e.get("tk"):
        return {"p": None, "reason": "no exact market for this line"}
    ticker, _, side = str(e["tk"]).partition(":")
    other = e.get("tko")
    cutoff, first = _t(e["cutoff"]), _t(e["first"])
    start = _t(e.get("start")) or cutoff
    if _minutes(cutoff, start) > EARLY_EXIT_MIN:
        return {"p": None, "reason": "the game left the board more than an hour before its listed start"}
    yes: Dict[str, float] = {}
    made: List[datetime] = []
    at = None
    for t in dict.fromkeys([ticker, *(e.get("tkp") or []), *([other] if other else [])]):
        tr = api.last_trade(t, cutoff.timestamp(), fetch=fetch, sleep=sleep)
        p = K._f(tr.get("yes_price_dollars")) if tr else None
        if p is None or not 0 < p < 1:
            return {"p": None, "reason": "no trade before the start" if not tr else "no usable price"}
        when = _trade_time(tr)
        if when is None:
            return {"p": None, "reason": "no usable trade time"}
        if when < first:
            return {"p": None, "reason": "no trade since the line was first seen"}
        if when < start - timedelta(hours=FRESH_H):
            return {"p": None, "reason": f"no trade in the last {FRESH_H:g} hours before the start"}
        yes[t] = p
        made.append(when)
        if t == ticker:
            at = tr.get("created_time")
    if _minutes(min(made), max(made)) > PAIR_MIN:
        return {"p": None, "reason": f"its markets last traded more than {PAIR_MIN} minutes apart"}
    lo, hi = (yes[t] for t in e["tkp"]) if e.get("tkp") else (None, None)
    win = 1.0 - yes[ticker] if side.lower() == "no" else yes[ticker]
    if other:
        win = win / (win + yes[other])
    return {"p": round(win, 4), "push": 0.0 if lo is None else max(0.0, round(lo - hi, 4)), "at": at}


def value(close: Optional[dict], price) -> Optional[float]:
    """What a bet at ``price`` was worth per $1 at the final price (push-aware); None without one."""
    if not close or close.get("p") is None:
        return None
    return ev(close["p"], american_to_decimal(price), close.get("push") or 0.0)


def load_closes(data_dir) -> Dict[str, dict]:
    f = Path(data_dir) / "closes.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def settled(c: Optional[dict]) -> bool:
    """A stored answer that is final: a price, or a plain "there is none".  A fetch that failed is stored
    too, with ``retry`` (how often it has failed so far), and is not: it will be asked for again."""
    return bool(c) and not c.get("retry")


def update_closes(data_dir, now_iso: Optional[str] = None, fetch: Optional[Callable] = None,
                  sleep: Optional[Callable[[float], None]] = None, limit: int = MAX_CLOSES) -> dict:
    """Fetch the final price of every first sighting whose game has started and store it in
    ``closes.json`` (once: a settled answer, price or not, is never asked for again).

    Each answer is written as it arrives, so a run that dies keeps what it had.  A fetch that fails is
    remembered and tried again on later runs, after every line that has not failed (the latest games
    first) and after those that have failed less often, so no line can keep another from being asked for.
    ``MAX_FAILS`` failures end the run: the exchange is not answering.  A line that has only ever failed
    is recorded as missing ``GIVE_UP_H`` hours after its start.  ``waiting`` counts the first sightings
    left without a settled answer, due or not; ``stored`` the settled answers."""
    closes = load_closes(data_dir)
    now = _t(now_iso) if now_iso else _now()
    path = Path(data_dir) / "closes.json"

    def save() -> None:
        path.write_text(json.dumps(closes, indent=1, sort_keys=True), encoding="utf-8")

    def tries(e: dict) -> int:
        return (closes.get(e["key"]) or {}).get("retry", 0)

    todo: Dict[str, dict] = {}
    for e in episodes(read_snapshots(data_dir)):
        if e["nth"] == 1 and not settled(closes.get(e["key"])) and (e["key"] not in todo or not e["far"]):
            todo[e["key"]] = e                  # a line listed twice (far, then within range) is asked for once
    due = [e for e in todo.values() if _t(e["start"]) is not None and _t(e["start"]) <= now]
    gone = [e for e in due if tries(e) and _minutes(_t(e["start"]), now) >= 60 * GIVE_UP_H]
    for e in gone:
        closes[e["key"]] = {"p": None, "reason": closes[e["key"]].get("reason") or "could not be fetched"}
    if gone:
        save()
    due = sorted((e for e in due if not settled(closes.get(e["key"]))),
                 key=lambda e: (tries(e), -_t(e["start"]).timestamp()))
    fetched = failed = 0
    for e in due[:limit]:
        if failed >= MAX_FAILS:
            break
        try:
            answer = fetch_close(e, fetch, sleep)
            fetched += 1
        except Exception as exc:  # noqa: BLE001 - one line down must not lose the others
            failed += 1
            answer = {"p": None, "reason": f"could not be fetched ({type(exc).__name__})", "retry": tries(e) + 1}
        closes[e["key"]] = answer
        save()
    return {"fetched": fetched, "failed": failed, "waiting": sum(1 for k in todo if not settled(closes.get(k))),
            "stored": sum(1 for c in closes.values() if settled(c))}


# ---------------------------------------------------------------------------
# the report
# ---------------------------------------------------------------------------

def verdict(games: int, mean: Optional[float], t: Optional[float]) -> dict:
    """The fixed rule (see the module docstring), with the review's thresholds."""
    if games >= MIN_CLOSES and t is not None and t <= -1.0:
        return {"status": "stopped", "why": f"at the final price these lines averaged {mean:+.1%} over {games} "
                                            "games: the book was not slow"}
    if games >= MIN_CLOSES and mean is not None:
        if mean < EDGE_BAR:
            return {"status": "watch", "why": f"only {mean:+.1%} at the final price over {games} games, under the "
                                              f"{EDGE_BAR:.0%} bar"}
        if t is not None and t >= 2.0:
            return {"status": "proven", "why": f"{mean:+.1%} at the final price over {games} games (t = {t:.1f}): "
                                               "worth building alerts"}
        return {"status": "collecting", "why": f"{mean:+.1%} at the final price over {games} games, not yet beyond doubt"}
    need = MIN_CLOSES - games
    return {"status": "collecting", "why": f"{need} more game{'' if need == 1 else 's'} with a final price needed"}


def _by_game(pairs: Iterable[tuple]) -> List[float]:
    """One number per game: the mean value of its lines."""
    games: Dict[str, List[float]] = {}
    for e, v in pairs:
        games.setdefault(e["gkey"], []).append(v)
    return [sum(vs) / len(vs) for vs in games.values()]


def _r(x: Optional[float], n: int) -> Optional[float]:
    return None if x is None else round(x, n)


def report(snaps: Iterable[dict], closes: Optional[Dict[str, dict]] = None, min_edge: float = MIN_EDGE,
           now: Optional[str] = None) -> dict:
    """How often a line qualified, how long it lasted, why it ended and what it was worth at the final price.

    ``now`` is when the report is written (default: the last snapshot): a line whose game has started by
    then and that has no settled final price is ``waiting``, which is how a stall shows."""
    snaps = sorted(snaps, key=lambda s: s["ts"])
    closes = closes or {}
    eps = episodes(snaps, min_edge)
    first = [e for e in eps if e["nth"] == 1 and not e["far"]]
    counted = {e["key"] for e in first}
    odd = [e for e in eps if e["nth"] == 1 and e["far"] and e["key"] not in counted]      # listed, never counted
    times = [_t(s["ts"]) for s in snaps]
    gaps = [_minutes(a, b) for a, b in zip(times, times[1:])]
    n_clean = len({line_key(r) for s in snaps for r in s.get("rows") or [] if clean(r) and not far(r)})

    ended = [e for e in first if found_gone(e)]
    still = {}
    for k in SURVIVAL:
        there = gone = 0
        for e in first:
            start = _t(e["start"])
            if start is not None and _minutes(_t(e["first"]), start) < k:
                continue                    # first seen under k minutes before its game: never watchable that long
            if e["seen_min"] >= k - EARLY_MIN:
                there += 1                  # seen at the k-minute check or later
            elif found_gone(e):
                gone += 1                   # the next check found it gone (if that check came late, it still counts)
        still[str(k)] = {"n": there + gone, "share": round(there / (there + gone), 4) if there + gone else None}

    got = [(e, v) for e in first for v in [value(closes.get(e["key"]), e["price"])] if v is not None]
    missing = Counter(closes[e["key"]].get("reason") or "no price" for e in first
                      if settled(closes.get(e["key"])) and closes[e["key"]].get("p") is None)
    as_of = _t(now) or (times[-1] if times else None)
    waiting = sum(1 for e in first if not settled(closes.get(e["key"])) and _t(e["start"]) is not None
                  and _t(e["start"]) <= as_of)
    game_values = _by_game(got)
    mean, t = _mean_t(game_values)
    late = [(e, value(closes[e["key"]], p)) for e, _ in got for p in [delayed_price(e, DELAY_MIN)] if p is not None]
    late_values = _by_game(late)
    late_mean, late_t = _mean_t(late_values)

    detail = [{"lg": e["lg"], "game": e["game"], "label": e["label"], "first": e["first"], "hrs": e["hrs"],
               "price": e["price"], "ev": e["ev"], "seen_min": e["seen_min"], "upper_min": e["upper_min"],
               "reason": e["reason"] or "still there", "far": e["far"],
               "at_close": _r(value(closes.get(e["key"]), e["price"]), 4)}
              for e in sorted(first + odd, key=lambda e: e["first"])]
    return {
        "window": {"from": snaps[0]["ts"] if snaps else None, "to": snaps[-1]["ts"] if snaps else None,
                   "snapshots": len(snaps), "every_min": round(statistics.median(gaps), 1) if gaps else None},
        "lines": {"clean": n_clean, "qualified": len(first), "share": round(len(first) / n_clean, 4) if n_clean else None,
                  "reopened": sum(1 for e in eps if e["nth"] > 1 and not e["far"]), "far": len(odd)},
        "lasted": {"n": len(first), "ended": len(ended),
                   "median_min": statistics.median(e["seen_min"] for e in ended) if ended else None,
                   "median_max": statistics.median(e["upper_min"] for e in ended) if ended else None,
                   "still_there": still},
        "ended": dict(Counter(e["reason"] or "still there" for e in first)),
        "value": {"n": len(got), "games": len(game_values), "waiting": waiting,
                  "no_final_price": sum(missing.values()), "missing": dict(missing),
                  "at_first_sight": _r(_mean_t(_by_game((e, e["ev"]) for e, _ in got))[0], 4),
                  "at_close": _r(mean, 4), "t": _r(t, 3),
                  "positive": round(sum(v > 0 for v in game_values) / len(game_values), 4) if game_values else None},
        "delayed": {"minutes": DELAY_MIN, "n": len(late), "games": len(late_values), "gone": len(got) - len(late),
                    "at_close": _r(late_mean, 4), "t": _r(late_t, 3)},
        "verdict": verdict(len(game_values), mean, t),
        "rule": RULE,
        "detail": detail,
    }


_ENDED = (("book moved", "the book moved its price"), ("sharp moved", "the sharp price moved"),
          ("both moved", "both moved"), ("line moved", "the book changed its number"),
          ("taken down", "the line was taken down"), ("game started", "the game started"),
          ("still there", "still there"))
_SPAN = {15: "15 minutes", 30: "30 minutes", 60: "1 hour", 120: "2 hours", 240: "4 hours"}


def _pct(x: Optional[float], digits: int = 1) -> str:
    return "n/a" if x is None else f"{100 * x:+.{digits}f}%"


def render_markdown(rep: dict) -> str:
    """The report in plain words (written to REPORT.md beside the data)."""
    w, n, last, v, d = rep["window"], rep["lines"], rep["lasted"], rep["value"], rep["delayed"]
    out = ["# Line watch", ""]
    if not w["snapshots"]:
        return "\n".join(out + ["No snapshots yet."]) + "\n"
    if w["snapshots"] == 1:
        out.append(f"1 snapshot at {w['from']}.")
    else:
        out.append(f"{w['snapshots']} snapshots from {w['from']} to {w['to']}"
                   + (f", about every {w['every_min']:g} minutes." if w["every_min"] else "."))
    out.append("")
    out.append(f"- **How often:** {n['qualified']} of {n['clean']} lines with a clean sharp price were at least "
               f"{MIN_EDGE:.0%} better than the sharp price at some point"
               + (f" ({100 * n['share']:.1f}%)." if n["share"] is not None else "."))
    if n["far"]:
        out[-1] += (f" {n['far']} more {'was' if n['far'] == 1 else 'were'} that much better only while over "
                    f"{100 * K.MAX_BOOK_GAP:g} points from the book's own price, likelier a wrong match or a stale "
                    "feed than a slow line: listed below, not counted.")
    if last["n"]:
        there = " · ".join(f"{_SPAN[int(k)]}: {100 * s['share']:.0f}% of {s['n']}" for k, s in last["still_there"].items()
                           if s["share"] is not None)
        if there:
            out.append(f"- **How long:** Still there after {there}. Each mark counts the lines first seen at least "
                       "that long before their game and watched that long.")
        if last["ended"]:
            one = last["ended"] == 1
            out.append(f"- **The {last['ended']} that ended while watched:** "
                       + ("it was" if one else "the typical one was")
                       + f" last seen {last['median_min']:g} minutes after its first sighting and found gone "
                       f"{last['median_max']:g} minutes after it.")
        out.append("- **Why they ended:** " + ", ".join(f"{text} {rep['ended'][k]}" for k, text in _ENDED
                                                         if rep["ended"].get(k)) + ".")
    if v["n"]:
        out.append(f"- **Worth at the final price:** {_pct(v['at_close'])} on average over {v['n']} lines in "
                   f"{v['games']} games (each game counts once"
                   + (f"; t = {v['t']:.1f}" if v["t"] is not None else "")
                   + f"), against {_pct(v['at_first_sight'])} when first seen. "
                   f"{100 * v['positive']:.0f}% of the games ended up better than fair.")
        if d["n"] or d["gone"]:
            out.append(f"- **Acting on an alert {d['minutes']}+ minutes later:** "
                       + (f"{_pct(d['at_close'])} over {d['n']} line{'' if d['n'] == 1 else 's'}" if d["n"]
                          else "no line was still there")
                       + f"; {d['gone']} had already gone.")
    else:
        out.append("- **Worth at the final price:** no line has a final price yet.")
    if v["no_final_price"]:
        one = v["no_final_price"] == 1
        out.append(f"- **No final price:** {v['no_final_price']} line{' has' if one else 's have'} no final price: "
                   + ", ".join(f"{why} ({k})" for why, k in sorted(v["missing"].items())) + ".")
    if v["waiting"]:
        one = v["waiting"] == 1
        out.append(f"- **Waiting:** {v['waiting']} line{'' if one else 's'} whose game has started "
                   f"{'is' if one else 'are'} still waiting for a final price.")
    out += ["", f"**Verdict:** {rep['verdict']['status']}: {rep['verdict']['why']}.", "", rep["rule"], "", CAVEAT, ""]
    recent = rep["detail"][-12:]
    if recent:
        out += ["| First seen (UTC) | Line | Price | Better than fair by | Lasted (min) | Ended | At the final price |",
                "|---|---|---|---|---|---|---|"]
        for x in reversed(recent):
            lasted = f"{x['seen_min']}" + ("+" if x["upper_min"] is None else f"–{x['upper_min']}")
            name = f"{x['label']} ({x['game']})" + (", not counted" if x["far"] else "")
            out.append(f"| {x['first'][5:16].replace('T', ' ')} | {name} | {x['price']} | "
                       f"{_pct(x['ev'])} | {lasted} | {x['reason']} | {_pct(x['at_close'])} |")
        out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# taking a snapshot
# ---------------------------------------------------------------------------

def scan_league(league: str, dates: Sequence[str], profile: dict, now_iso: str, fetch: Optional[Callable] = None,
                sleep: Optional[Callable[[float], None]] = None) -> List[dict]:
    """One scan per date, fetching the league's open Kalshi markets once for all of them."""
    cfg = K._league(league)
    markets: List[dict] = []
    for kind in K.KINDS:
        markets += api.markets(series=cfg[kind], status="open", fetch=fetch, sleep=sleep)
    return [K.scan_games(league, K._espn_get(K.scoreboard_url(league, d), fetch, sleep), markets, profile, now_iso)
            for d in dates]


def snap(data_dir, leagues: Sequence[str] = LEAGUES, days: int = 2, profile: Optional[dict] = None,
         now: Optional[datetime] = None, scanner: Optional[Callable] = None, until: Optional[str] = None) -> dict:
    """Scan every league for today and the next ``days - 1`` days (Eastern) and store one snapshot.

    A league whose scan fails is recorded under ``errors`` and the rest are kept; ``failed`` (nothing
    stored) only when no league could be scanned.  After ``until`` (an Eastern date, inclusive) the
    measuring window is over and nothing is fetched."""
    now = now or _now()
    if until and now.astimezone(K._eastern()).date().isoformat() > str(until):
        return {"status": "window over", "until": str(until)}
    if profile is None:
        from .profile import load_profile
        profile = load_profile()
    scanner = scanner or scan_league
    dates, now_iso = et_dates(now, days), _iso(now)
    scans: List[dict] = []
    done: List[str] = []
    errors: Dict[str, str] = {}
    for lg in leagues:
        try:
            got = scanner(lg, dates, profile, now_iso)
        except Exception as exc:  # noqa: BLE001 - one league down must not lose the others
            errors[lg] = f"{type(exc).__name__}: {exc}"
            continue
        done.append(lg)
        scans += [dict(sc, league=lg) for sc in got]
    if not done:
        return {"status": "failed", "ts": now_iso, "errors": errors}
    s = snapshot(scans, now_iso, errors, leagues=done)
    path = write_snapshot(data_dir, s)
    return {"status": "ok", "ts": now_iso, "rows": len(s["rows"]), "leagues": s["leagues"], "errors": errors,
            "file": str(path)}
