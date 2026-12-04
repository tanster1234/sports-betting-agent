"""Line watch: how long does a book's line stay better than the sharp price, and what is it worth?

A measuring tool, not a betting tool.  The daily scan looks once, in the morning; this takes a
snapshot of every DraftKings main line against the Kalshi exchange every few minutes and answers the
one question that decides whether speed can beat the book: *how long does a wrong line stay wrong?*

* A **snapshot** keeps every scanned line (``kalshi.scan_games`` rows, compacted), with the Kalshi
  market its final price will come from.
* A line **qualifies** when its sharp price is clean (liquid, on an exact strike, not flagged
  suspect) and the book's price is at least ``MIN_EDGE`` (1%) better than the sharp mid.
* An **episode** is a run of consecutive snapshots in which a line qualifies.  It ends when the book
  moves its price, the sharp price moves, the book changes its number or takes the line down, the
  sharp quote goes thin, or the game starts.  A snapshot whose scan of that league failed says
  nothing and ends nothing.  ``seen_min`` (first to last sighting) is the least the line lasted,
  ``upper_min`` (first sighting to the snapshot that found it gone) the most.
* The **final price** of a line is the exchange's last trade before the start in the exact market of
  that line (``kalshi.closing_price``), with the push of a whole-number line read from the two
  strikes around it.  Only the first episode of a line is valued: a bettor takes a line once.
* Two lines of one game share its news, so every game counts once (the mean of its lines) in the
  average and in the t-statistic.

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
LEAGUES = ("nfl", "ncaaf", "nba", "nhl")
MAX_CLOSES = 60                     # final prices fetched in one run (two-second pacing per call)
ROW_KEYS = ("game", "start", "market", "side", "label", "line", "price", "p_mid", "p_low", "push", "ev_mid", "book_p")
CAVEAT = ("Prices are DraftKings' as ESPN shows them, which can trail the app by a few minutes: a line seen in "
          "one snapshot only may never have been there to bet.")
RULE = (f"A line counts when its sharp price is clean and the book's price is at least {MIN_EDGE:.0%} better than "
        f"it. Each game counts once. Verdict after {MIN_CLOSES} games with a final price: proven at "
        f"{EDGE_BAR:+.0%} or better with t >= 2, stopped at t <= -1, otherwise watch or keep collecting.")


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
            key = (lg, r["game"], r["start"], r["market"], r["side"], r["line"])
            if key in seen:
                continue
            seen.add(key)
            close = r.get("close") or {}
            rows.append({"lg": lg, **{k: r.get(k) for k in ROW_KEYS}, "liquid": bool(r.get("liquid")),
                         "exact": bool(r.get("exact")), "suspect": bool(r.get("suspect")),
                         "tk": close.get("win"), "tkp": close.get("push")})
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

def line_key(r: dict) -> str:
    return f"{r['lg']}|{r['game']}|{r['start']}|{r['market']}|{r['side']}|{r['line']}"


def clean(r: dict) -> bool:
    """The sharp price of this line can be trusted: liquid, on an exact strike, not flagged suspect."""
    return bool(r.get("liquid") and r.get("exact") and not r.get("suspect"))


def qualifies(r: dict, min_edge: float = MIN_EDGE) -> bool:
    return clean(r) and r.get("ev_mid") is not None and r["ev_mid"] >= min_edge


def _why(last: dict, r: Optional[dict], siblings: set) -> str:
    """Why a line stopped qualifying: ``r`` is its row in the snapshot that found it gone (None: no row)."""
    if r is None:
        same_bet = (last["lg"], last["game"], last["start"], last["market"], last["side"])
        return "line moved" if same_bet in siblings else "taken down"
    if not clean(r) or r.get("ev_mid") is None:
        return "no clean sharp price"
    book = american_to_decimal(r["price"]) < american_to_decimal(last["price"]) - 1e-9
    sharp = r["p_mid"] < last["p_mid"] - 1e-9
    if book and sharp:
        return "both moved"
    return "book moved" if book else "sharp moved"


def episodes(snaps: Iterable[dict], min_edge: float = MIN_EDGE) -> List[dict]:
    """Every run of consecutive snapshots in which a line qualified, in order of first sighting."""
    out: List[dict] = []
    running: Dict[str, dict] = {}
    last_row: Dict[str, dict] = {}
    count: Dict[str, int] = {}

    def finish(e: dict, when: datetime, reason: str) -> None:
        e.update({"end": _iso(when), "upper_min": round(_minutes(_t(e["first"]), when)), "reason": reason})

    for s in sorted(snaps, key=lambda x: x["ts"]):
        ts = _t(s["ts"])
        scanned = set(s.get("leagues") or [])
        rows = {line_key(r): r for r in s.get("rows") or []}
        siblings = {(r["lg"], r["game"], r["start"], r["market"], r["side"]) for r in rows.values()}
        for key, e in list(running.items()):
            start = _t(e["start"])
            if start is not None and ts >= start:
                finish(e, start, "game started")
            elif e["lg"] not in scanned:
                continue                                    # that league's scan failed: no news either way
            elif key in rows and qualifies(rows[key], min_edge):
                r = rows[key]
                last_row[key] = r
                e["last"], e["n_seen"] = s["ts"], e["n_seen"] + 1
                e["later"].append({"min": round(_minutes(_t(e["first"]), ts)), "price": r["price"], "ev": r["ev_mid"]})
                continue
            else:
                finish(e, ts, _why(last_row[key], rows.get(key), siblings))
            del running[key]
        for key, r in rows.items():
            start = _t(r["start"])
            if key in running or not qualifies(r, min_edge) or (start is not None and ts >= start):
                continue
            count[key] = count.get(key, 0) + 1
            e = {"key": key, "lg": r["lg"], "game": r["game"], "start": r["start"], "market": r["market"],
                 "side": r["side"], "label": r["label"], "line": r["line"], "nth": count[key],
                 "first": s["ts"], "last": s["ts"], "end": None, "seen_min": 0, "upper_min": None, "n_seen": 1,
                 "price": r["price"], "p_mid": r["p_mid"], "ev": r["ev_mid"],
                 "hrs": None if start is None else round(_minutes(ts, start) / 60.0, 1),
                 "reason": None, "later": [], "tk": r.get("tk"), "tkp": r.get("tkp")}
            running[key], last_row[key] = e, r
            out.append(e)
    for e in out:
        e["seen_min"] = round(_minutes(_t(e["first"]), _t(e["last"])))
    return out


def delayed_price(e: dict, minutes: float = DELAY_MIN) -> Optional[str]:
    """The book's price at the first later sighting at least ``minutes`` after the first, or None: gone."""
    return next((x["price"] for x in e["later"] if x["min"] >= minutes), None)


# ---------------------------------------------------------------------------
# the final price
# ---------------------------------------------------------------------------

def fetch_close(e: dict, fetch: Optional[Callable] = None, sleep: Optional[Callable[[float], None]] = None) -> dict:
    """The exchange's last trade before the start for this exact line: ``{p, push, at}``, or
    ``{p: None, reason}`` when there is no market or no trade."""
    if not e.get("tk"):
        return {"p": None, "reason": "no exact market for this line"}
    ticker, _, side = str(e["tk"]).partition(":")
    yes: Dict[str, Optional[float]] = {}
    at = None
    for t in dict.fromkeys([ticker, *(e.get("tkp") or [])]):
        tr = api.last_trade(t, _t(e["start"]).timestamp(), fetch=fetch, sleep=sleep)
        p = K._f(tr.get("yes_price_dollars")) if tr else None
        if p is None or not 0 < p < 1:
            return {"p": None, "reason": "no trade before the start" if not tr else "no usable price"}
        yes[t] = p
        if t == ticker:
            at = tr.get("created_time")
    lo, hi = (yes[t] for t in e["tkp"]) if e.get("tkp") else (None, None)
    win = 1.0 - yes[ticker] if side.lower() == "no" else yes[ticker]
    return {"p": round(win, 4), "push": 0.0 if lo is None else max(0.0, round(lo - hi, 4)), "at": at}


def value(close: Optional[dict], price) -> Optional[float]:
    """What a bet at ``price`` was worth per $1 at the final price (push-aware); None without one."""
    if not close or close.get("p") is None:
        return None
    return ev(close["p"], american_to_decimal(price), close.get("push") or 0.0)


def load_closes(data_dir) -> Dict[str, dict]:
    f = Path(data_dir) / "closes.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def update_closes(data_dir, now_iso: Optional[str] = None, fetch: Optional[Callable] = None,
                  sleep: Optional[Callable[[float], None]] = None, limit: int = MAX_CLOSES) -> dict:
    """Fetch the final price of every first sighting whose game has started and store it in
    ``closes.json`` (once: a stored answer, price or not, is never asked for again)."""
    closes = load_closes(data_dir)
    now = _t(now_iso) if now_iso else _now()
    todo = [e for e in episodes(read_snapshots(data_dir)) if e["nth"] == 1 and e["key"] not in closes]
    due = [e for e in todo if _t(e["start"]) is not None and _t(e["start"]) <= now][:limit]
    for e in due:
        closes[e["key"]] = fetch_close(e, fetch, sleep)
    if due:
        (Path(data_dir) / "closes.json").write_text(json.dumps(closes, indent=1, sort_keys=True), encoding="utf-8")
    return {"fetched": len(due), "waiting": len(todo) - len(due), "stored": len(closes)}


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
    games: Dict[tuple, List[float]] = {}
    for e, v in pairs:
        games.setdefault((e["lg"], e["game"], e["start"]), []).append(v)
    return [sum(vs) / len(vs) for vs in games.values()]


def _r(x: Optional[float], n: int) -> Optional[float]:
    return None if x is None else round(x, n)


def report(snaps: Iterable[dict], closes: Optional[Dict[str, dict]] = None, min_edge: float = MIN_EDGE) -> dict:
    """How often a line qualified, how long it lasted, why it ended and what it was worth at the final price."""
    snaps = sorted(snaps, key=lambda s: s["ts"])
    closes = closes or {}
    eps = episodes(snaps, min_edge)
    first = [e for e in eps if e["nth"] == 1]
    times = [_t(s["ts"]) for s in snaps]
    gaps = [_minutes(a, b) for a, b in zip(times, times[1:])]
    n_clean = len({line_key(r) for s in snaps for r in s.get("rows") or [] if clean(r)})

    still = {}
    for k in SURVIVAL:                      # judged only on lines watched for at least k minutes
        seen = [e for e in first if e["end"] is not None or _minutes(_t(e["first"]), times[-1]) >= k]
        still[str(k)] = {"n": len(seen), "share": round(sum(e["seen_min"] >= k for e in seen) / len(seen), 4) if seen else None}
    ended = [e["upper_min"] for e in first if e["upper_min"] is not None]

    got = [(e, v) for e in first for v in [value(closes.get(e["key"]), e["price"])] if v is not None]
    game_values = _by_game(got)
    mean, t = _mean_t(game_values)
    late = [(e, value(closes[e["key"]], p)) for e, _ in got for p in [delayed_price(e, DELAY_MIN)] if p is not None]
    late_values = _by_game(late)
    late_mean, late_t = _mean_t(late_values)

    detail = [{"lg": e["lg"], "game": e["game"], "label": e["label"], "first": e["first"], "hrs": e["hrs"],
               "price": e["price"], "ev": e["ev"], "seen_min": e["seen_min"], "upper_min": e["upper_min"],
               "reason": e["reason"] or "still there", "at_close": _r(value(closes.get(e["key"]), e["price"]), 4)}
              for e in first]
    return {
        "window": {"from": snaps[0]["ts"] if snaps else None, "to": snaps[-1]["ts"] if snaps else None,
                   "snapshots": len(snaps), "every_min": round(statistics.median(gaps), 1) if gaps else None},
        "lines": {"clean": n_clean, "qualified": len(first), "share": round(len(first) / n_clean, 4) if n_clean else None,
                  "reopened": len(eps) - len(first)},
        "lasted": {"n": len(first), "median_min": statistics.median(e["seen_min"] for e in first) if first else None,
                   "median_max": statistics.median(ended) if ended else None, "still_there": still},
        "ended": dict(Counter(e["reason"] or "still there" for e in first)),
        "value": {"n": len(got), "games": len(game_values),
                  "no_final_price": sum(1 for e in first if e["key"] in closes and closes[e["key"]].get("p") is None),
                  "at_first_sight": _r(sum(e["ev"] for e, _ in got) / len(got), 4) if got else None,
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
          ("taken down", "the line was taken down"), ("no clean sharp price", "the sharp price went thin"),
          ("game started", "the game started"), ("still there", "still there"))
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
    if last["n"]:
        there = " · ".join(f"{_SPAN[int(k)]}: {100 * s['share']:.0f}%" for k, s in last["still_there"].items()
                           if s["share"] is not None)
        gone = "" if last["median_max"] is None else f", and gone at most {last['median_max']:g} minutes after it"
        out.append(f"- **How long:** the typical line was last seen {last['median_min']:g} minutes after its first "
                   f"sighting{gone}. Still there after {there}.")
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
                       + (f"{_pct(d['at_close'])} over {d['n']} lines" if d["n"] else "no line was still there")
                       + f"; {d['gone']} had already gone.")
    else:
        out.append("- **Worth at the final price:** no line has a final price yet.")
    out += ["", f"**Verdict:** {rep['verdict']['status']}: {rep['verdict']['why']}.", "", rep["rule"], "", CAVEAT, ""]
    recent = rep["detail"][-12:]
    if recent:
        out += ["| First seen (UTC) | Line | Price | Better than fair by | Lasted (min) | Ended | At the final price |",
                "|---|---|---|---|---|---|---|"]
        for x in reversed(recent):
            lasted = f"{x['seen_min']}" + ("+" if x["upper_min"] is None else f"–{x['upper_min']}")
            out.append(f"| {x['first'][5:16].replace('T', ' ')} | {x['label']} ({x['game']}) | {x['price']} | "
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
