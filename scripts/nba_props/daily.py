#!/usr/bin/env python3
"""Daily paper test of NBA player props: update the data, price today's lines, grade yesterday's.  See README.md.

  python daily.py update                      # new finished games: lines and box scores
  python daily.py picks  [--date 2026-12-26]  # DraftKings' prices now -> paper picks for that day
  python daily.py fanduel --credits 8         # optional: FanDuel's price on the day's picks (The Odds API)
  python daily.py grade                       # closing prices and results for finished picks
  python daily.py report [--format json]      # running totals and the gate
  python daily.py card   [--date 2026-12-26]  # the day's picks in the shape the Today's Bet page shows
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lines as L  # noqa: E402

DATA = Path(os.environ.get("NBA_PROPS_DATA") or L.ROOT / "data" / "nba")
ARCHIVE = Path(os.environ.get("NBA_BOX_DIR") or "/home/user/sportsdataverse/hoopr-nba-data") / "nba"
SEASON = 2027
OLDER = {2024: "2023-12-01", 2025: "", 2026: ""}      # season -> first day with ESPN BET props (it stops after Nov 2025)
ET = ZoneInfo("America/New_York")
BAR = 0.02
STAKE = 1.0
ODDS_API = {1: "player_points", 2: "player_assists", 3: "player_rebounds", 4: "player_threes", 5: "player_steals", 6: "player_blocks",
            87: "player_points_assists", 88: "player_points_rebounds", 89: "player_rebounds_assists",
            90: "player_points_rebounds_assists"}


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def american(price: float) -> str:
    return f"+{100 * (price - 1):.0f}" if price >= 2 else f"-{100 / (price - 1):.0f}"


def load_json(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1))
    tmp.replace(path)


# ------------------------------------------------------------------------------------------------ data

def scoreboard(day: str) -> List[dict]:
    """The day's games (US Eastern date): id, name, start, team ids, finished or not."""
    d = L.get(f"{L.SITE}/scoreboard?dates={day.replace('-', '')}") or {}
    out = []
    for e in d.get("events", []):
        c = e["competitions"][0]
        side = {x["homeAway"]: x for x in c["competitors"]}
        out.append(dict(id=int(e["id"]), name=e.get("shortName", ""), start=e["date"], season=(e.get("season") or {}).get("year"),
                        type=(e.get("season") or {}).get("type"), done=bool(e["status"]["type"]["completed"]),
                        state=e["status"]["type"]["state"], home=int(side["home"]["team"]["id"]), away=int(side["away"]["team"]["id"])))
    return out


def game_line(event_id: int, which: str) -> Optional[List[Optional[float]]]:
    """DraftKings' home spread and total: ``which`` is open, close or current."""
    d = L.get(f"{L.CORE}/{event_id}/competitions/{event_id}/odds/{L.DRAFTKINGS}")
    if not d:
        return None

    def num(x):
        try:
            return float(str((x or {}).get("american")).replace("+", ""))
        except ValueError:
            return None
    home = d.get("homeTeamOdds") or {}
    pair = [num((home.get(which) or {}).get("pointSpread")), num((d.get(which) or {}).get("total"))]
    if pair[0] is None and d.get("spread") is not None:
        pair[0] = float(d["spread"])
    if pair[1] is None and d.get("overUnder") is not None:
        pair[1] = float(d["overUnder"])
    return pair


def box_from_espn(event_id: int) -> List[dict]:
    """Player rows of one finished game from ESPN's box score, in the model's format."""
    d = L.get(f"{L.SITE}/summary?event={event_id}") or {}
    comp = d["header"]["competitions"][0]
    side = {int(x["team"]["id"]): x["homeAway"] for x in comp["competitors"]}
    day = dt.datetime.strptime(comp["date"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=dt.timezone.utc).timestamp() / 86400
    out = []
    for team in (d.get("boxscore") or {}).get("players", []):
        tid = int(team["team"]["id"])
        block = team["statistics"][0]
        for a in block.get("athletes", []):
            if len(a.get("stats") or []) != len(block["keys"]):
                continue
            v = dict(zip(block["keys"], a["stats"]))
            try:
                minutes = float(v["minutes"])
                fgm3, fg3a = map(float, v["threePointFieldGoalsMade-threePointFieldGoalsAttempted"].split("-"))
                fga = float(v["fieldGoalsMade-fieldGoalsAttempted"].split("-")[1])
                fta = float(v["freeThrowsMade-freeThrowsAttempted"].split("-")[1])
            except (KeyError, ValueError, IndexError):
                continue
            if minutes <= 0:
                continue
            pos = ((a["athlete"].get("position") or {}).get("abbreviation") or "F")[-1:]
            out.append(dict(game=event_id, ath=int(a["athlete"]["id"]), name=a["athlete"].get("displayName", ""), team=tid,
                            opp=next(t for t in side if t != tid), day=day, season=SEASON, start=bool(a.get("starter")),
                            home=side[tid] == "home", pos={"G": 0, "F": 1, "C": 2}.get(pos, 1),
                            x=[minutes, float(v["points"]), float(v["assists"]), float(v["rebounds"]), fgm3, float(v["steals"]),
                               float(v["blocks"]), fg3a, fga, fta, float(v["turnovers"]), float(v["offensiveRebounds"])]))
    return out


def fetch_game(game: dict) -> str:
    path = DATA / "raw" / f"{game['id']}.json.gz"
    if path.exists():
        return "kept"
    provider = L.DRAFTKINGS if game["season"] == SEASON else L.ESPN_BET
    rows = L.event_props(game["id"], provider)
    L.write_gz(path, dict(season=game["season"], start=game["start"], id=game["id"], provider=provider, rows=rows))
    return "new" if rows else "no lines"


def older_games() -> List[dict]:
    import pyarrow.parquet as pq
    out = []
    for season, first in OLDER.items():
        t = pq.read_table(ARCHIVE / "schedules" / "parquet" / f"nba_schedule_{season}.parquet", columns=["id", "start_date"]).to_pydict()
        for i, s in zip(t["id"], t["start_date"]):
            if s and s >= first and not (season == 2026 and s >= "2025-12-06"):
                out.append(dict(id=int(i), start=s, season=season))
    return out


def update(args) -> dict:
    """Finished games since the last run (all of them on a fresh machine)."""
    import pyarrow.parquet as pq
    done = load_json(DATA / "days.json", {})
    day, today = dt.date(2026, 10, 20), dt.datetime.now(ET).date()
    if args.today:
        today += dt.timedelta(days=1)
    todo = []
    while day < today:
        key = day.isoformat()
        if not done.get(key):
            todo.append(key)
        day += dt.timedelta(days=1)
    with ThreadPoolExecutor(5) as ex:
        boards = dict(zip(todo, ex.map(scoreboard, todo)))
    games = [g for gs in boards.values() for g in gs if g["done"] and g["season"] == SEASON and g["type"] in (2, 3, 5)]
    if not args.skip_older:
        games += older_games()
    games = [g for g in games if not (DATA / "raw" / f"{g['id']}.json.gz").exists() or g["season"] == SEASON]
    with ThreadPoolExecutor(5) as ex:
        kinds = list(ex.map(fetch_game, games))
    this = [g for g in games if g["season"] == SEASON]
    gl = load_json(DATA / "game_lines.json", {})
    need = [g for g in this if str(g["id"]) not in gl]
    with ThreadPoolExecutor(5) as ex:
        for g, v in zip(need, ex.map(lambda g: game_line(g["id"], "open"), need)):
            if v:
                gl[str(g["id"])] = v
    save_json(DATA / "game_lines.json", gl)
    have = set(pq.read_table(ARCHIVE / "player_box" / "parquet" / f"player_box_{SEASON}.parquet", columns=["game_id"]).to_pydict()["game_id"])
    extra = [g for g in this if g["id"] not in have and not (DATA / "box" / f"{g['id']}.json.gz").exists()]
    with ThreadPoolExecutor(5) as ex:
        for g, rows in zip(extra, ex.map(lambda g: box_from_espn(g["id"]), extra)):
            if rows:
                L.write_gz(DATA / "box" / f"{g['id']}.json.gz", dict(id=g["id"], rows=rows))
    for key, gs in boards.items():
        done[key] = all(g["done"] or g["state"] == "post" for g in gs)
    save_json(DATA / "days.json", done)
    return dict(days_checked=len(todo), games=len(games), new=kinds.count("new"), no_lines=kinds.count("no lines"), box_from_espn=len(extra))


def load_rows():
    """Every player-game from 2022-23 on, plus names."""
    import model
    import pyarrow.parquet as pq
    rows, names = [], {}
    for season in range(2023, SEASON + 1):
        path = ARCHIVE / "player_box" / "parquet" / f"player_box_{season}.parquet"
        rows += model.parquet_rows(path)
        t = pq.read_table(path, columns=["athlete_id", "athlete_display_name"]).to_pydict()
        names.update({int(a): n for a, n in zip(t["athlete_id"], t["athlete_display_name"]) if a is not None})
    have = {r["game"] for r in rows}
    for path in sorted((DATA / "box").glob("*.json.gz")):
        d = L.read_gz(path)
        if d["id"] not in have:
            rows += d["rows"]
            names.update({r["ath"]: r["name"] for r in d["rows"]})
    return rows, names


def line_table(rows: List[dict], before: Optional[float] = None):
    """Past lines joined to results: one row per player, market and game (model.COLS)."""
    import model
    import numpy as np
    actual = {(r["game"], r["ath"]): r["x"] for r in rows}
    out = []
    for path in sorted((DATA / "raw").glob("*.json.gz")):
        g = L.read_gz(path)
        if before is not None and model.utc_day(g["start"]) >= before:
            continue
        for m in L.main_lines(g["rows"], g["provider"]):
            x = actual.get((int(g["id"]), int(m["athlete"])))
            if x is None:
                continue
            v = sum(x[k] for k in model.PARTS[m["market"]])
            out.append([g["season"], int(g["id"]), int(m["athlete"]), m["market"], v, *m["open"], *m["last"]])
    return np.array([[float("nan") if c is None else c for c in r] for r in out], float)


def game_lines() -> Dict[int, tuple]:
    import pyarrow.parquet as pq
    t = pq.read_table(ARCHIVE / "betting_lines" / "closing_lines_odds_api.parquet").to_pydict()
    nan = float("nan")
    out = {int(g): (h if h is not None else nan, o if o is not None else nan) for g, h, o in zip(t["game_id"], t["home_point"], t["over_under"])}
    for g, (h, o) in load_json(DATA / "game_lines.json", {}).items():
        out[int(g)] = (h if h is not None else nan, o if o is not None else nan)
    return out


# ------------------------------------------------------------------------------------------------ picks

def price_slate(slate: List[dict], rows: List[dict], names: Dict[int, str], gl: Dict[int, tuple], bar: float = BAR) -> List[dict]:
    """Paper picks for a slate.  Each game: id, name, start, home, away, line (home spread, total), props (main_lines
    records whose ``price_now`` is the line being priced).  ``rows`` must hold only games finished before the slate."""
    import model
    import numpy as np
    first = min(model.utc_day(g["start"]) for g in slate)
    latest = {}
    for r in sorted(rows, key=lambda r: r["day"]):
        latest[r["ath"]] = r
    table = line_table(rows, before=first)
    future, new, info = [], [], {}
    for g in slate:
        gl = {**gl, g["id"]: tuple(g["line"])}
        people = set()
        for m in g["props"]:
            a, r = int(m["athlete"]), latest.get(int(m["athlete"]))
            if r is None or r["team"] not in (g["home"], g["away"]) or m["price_now"][0] is None:
                continue
            new.append([SEASON, g["id"], a, m["market"], float("nan"), *m["price_now"], float("nan"), float("nan"), float("nan")])
            info[(g["id"], a, m["market"])] = (g, m)
            people.add(a)
        for a in people:
            r = latest[a]
            home = r["team"] == g["home"]
            future.append(dict(game=g["id"], ath=a, team=r["team"], opp=g["away"] if home else g["home"], day=model.utc_day(g["start"]),
                               season=SEASON, start=False, home=home, pos=r["pos"], x=[0.0] * len(L.STATS), future=True))
    if not new:
        return []
    hist = model.history(rows + future)
    cols, M, meta = model.features(np.vstack([table, np.array(new, float)]), hist, gl)
    today = meta["rows"] >= len(table)
    predict = model.fit(cols, M, meta, ~today)
    sub = {k: v[today] for k, v in meta.items()}
    out = []
    for c in model.choose(predict(M[today], sub["p"]), sub, bar):
        g, m = info[(c["game"], c["athlete"], c["market"])]
        side = 1 if c["side"] == "over" else 2
        out.append(dict(id=f"{g['id']}-{c['athlete']}", game=g["id"], event=g["name"], start=g["start"], athlete=c["athlete"],
                        player=names.get(c["athlete"], str(c["athlete"])), market=c["market"], stat=L.MARKETS[c["market"]][0],
                        side=c["side"], line=c["line"], price=round(c["price"], 4), american=american(c["price"]), p=round(c["p"], 4),
                        value=round(c["value"], 4), average=round(c["average"], 1), open_line=m["open"][0],
                        open_price=round(m["open"][side], 4) if m["open"][side] else None))
    return out


def picks(args) -> dict:
    day = args.date or dt.datetime.now(ET).date().isoformat()
    path = DATA / "paper" / f"{day}.json"
    if path.exists() and not args.force:
        return dict(error=f"{path.name} already has {len(json.loads(path.read_text())['picks'])} picks; one look a day decides the test (--force overwrites)")
    at = now()
    games = [g for g in scoreboard(day) if g["state"] == "pre" and dt.datetime.strptime(g["start"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=dt.timezone.utc)
             > at + dt.timedelta(minutes=args.lead)]
    with ThreadPoolExecutor(4) as ex:
        props = list(ex.map(lambda g: L.event_props(g["id"]), games))
        lines = list(ex.map(lambda g: game_line(g["id"], "current") or [None, None], games))
    L.write_gz(DATA / "snap" / f"{day}_{at:%H%M}.json.gz", dict(at=iso(at), games=[dict(g, rows=p, line=ln) for g, p, ln in zip(games, props, lines)]))
    slate, n = [], 0
    for g, p, ln in zip(games, props, lines):
        ms = [dict(m, price_now=m["last"]) for m in L.main_lines(p) if m["last"][0] is not None]
        n += len(ms)
        if ms:
            slate.append(dict(g, props=ms, line=[float("nan") if v is None else v for v in ln]))
    doc = dict(date=day, at=iso(at), games=len(games), games_with_lines=len(slate), lines=n, bar=args.bar, picks=[])
    if slate:
        rows, names = load_rows()
        doc["picks"] = price_slate(slate, rows, names, game_lines(), args.bar)
        doc["trained_through"] = iso(dt.datetime.fromtimestamp(max(r["day"] for r in rows) * 86400, dt.timezone.utc))
    save_json(path, doc)
    return doc


def fanduel(args) -> dict:
    """FanDuel's price on the day's picks, for the games and markets that hold the most of them, within a credit budget
    (The Odds API charges one credit per market per game)."""
    from betlab.fetch import fetch_json, odds_api
    day = args.date or dt.datetime.now(ET).date().isoformat()
    path = DATA / "paper" / f"{day}.json"
    doc = json.loads(path.read_text())
    count: Dict[tuple, int] = {}
    for p in doc["picks"]:
        count[(p["event"], p["market"])] = count.get((p["event"], p["market"]), 0) + 1
    wanted = sorted(count, key=lambda k: -count[k])[: args.credits]
    if not wanted:
        return dict(priced=0, picks=len(doc["picks"]))
    events, _ = fetch_json(odds_api.events_url("nba"))
    quota, found = None, 0
    for name in sorted({k[0] for k in wanted}):
        mine = [p for p in doc["picks"] if p["event"] == name]
        match = [e for e in events if _teams_match(name, e)
                 and abs((_when(e["commence_time"]) - _when(mine[0]["start"])).total_seconds()) < 5400]
        if len(match) != 1:
            continue
        got = odds_api.get_event_odds("nba", match[0]["id"], markets=tuple(ODDS_API[m] for n, m in wanted if n == name))
        quota = got["quota"].get("x-requests-remaining")
        for p in mine:
            best = best_offer(p, [r for r in got["rows"] if r["book"] == "fanduel" and r["market"] == ODDS_API[p["market"]]])
            if best:
                p["fanduel"] = best
                found += 1
    save_json(path, doc)
    return dict(priced=found, picks=len(doc["picks"]), credits_left=quota)


def best_offer(pick: dict, rows: List[dict]) -> Optional[dict]:
    """The best main line another book has on the pick's side, valued at the model's chance moved to that line."""
    offers: Dict[float, dict] = {}
    for r in rows:
        if _plain(r["description"]) == _plain(pick["player"]):
            offers.setdefault(r["point"], {})[r["name"].lower()] = L._price(r["price"])
    best = None
    for line, v in offers.items():
        if not L.usable(v.get("over"), v.get("under")):
            continue
        over = L.move_line(pick["p"] if pick["side"] == "over" else 1 - pick["p"], pick["line"], line, L.spread_of(pick["market"], pick["line"]))
        price = v[pick["side"]]
        value = (over if pick["side"] == "over" else 1 - over) * price - 1
        if best is None or value > best["value"]:
            best = dict(line=line, price=round(price, 4), american=american(price), value=round(value, 4))
    return best


def _when(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def _plain(name: str) -> str:
    t = re.sub(r"[^a-z ]", "", unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower())
    return re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", t).replace(" ", "")


def _teams_match(short: str, event: dict) -> bool:
    """ESPN's "OKC @ LAL" against full team names, by the abbreviations ESPN uses."""
    names = {"ATL": "Hawks", "BOS": "Celtics", "BKN": "Nets", "CHA": "Hornets", "CHI": "Bulls", "CLE": "Cavaliers", "DAL": "Mavericks",
             "DEN": "Nuggets", "DET": "Pistons", "GS": "Warriors", "HOU": "Rockets", "IND": "Pacers", "LAC": "Clippers", "LAL": "Lakers",
             "MEM": "Grizzlies", "MIA": "Heat", "MIL": "Bucks", "MIN": "Timberwolves", "NO": "Pelicans", "NY": "Knicks", "OKC": "Thunder",
             "ORL": "Magic", "PHI": "76ers", "PHX": "Suns", "POR": "Trail Blazers", "SA": "Spurs", "SAC": "Kings", "TOR": "Raptors",
             "UTAH": "Jazz", "WSH": "Wizards"}
    parts = short.replace(" VS ", " @ ").split(" @ ")
    return len(parts) == 2 and event["away_team"].endswith(names.get(parts[0], "?")) and event["home_team"].endswith(names.get(parts[1], "?"))


# ------------------------------------------------------------------------------------------------ grading

def grade_doc(doc: dict, closes: Dict[int, List[dict]], actual: Dict[tuple, List[float]], finished: set) -> int:
    """Fill in the closing price and the result of every pick whose game is over.  Returns how many were graded."""
    n = 0
    for p in doc["picks"]:
        if p.get("result") or p["game"] not in finished:
            continue
        x = actual.get((p["game"], p["athlete"]))
        if x is None:
            p.update(result="void", ret=0.0, close=None, close_value=None)
            n += 1
            continue
        v = sum(x[L.STATS.index(s)] for s in L.MARKETS[p["market"]][1])
        rec = next((m for m in closes.get(p["game"], []) if int(m["athlete"]) == p["athlete"] and m["market"] == p["market"]), None)
        close = rec["last"] if rec else (None, None, None)
        value = L.close_value(p, close)
        p.update(actual=v, result=L.result_of(p["side"], p["line"], v), close=None if close[0] is None else [close[0], round(close[1], 4), round(close[2], 4)],
                 close_value=None if value is None else round(value, 4))
        p["ret"] = round(L.profit(p["result"], p["price"]), 4)
        if p.get("open_price") and p.get("open_line") is not None:
            at_open = L.close_value(p, close, line=p["open_line"], price=p["open_price"])
            p["open_value"] = None if at_open is None else round(at_open, 4)
        if p.get("fanduel"):
            f = p["fanduel"]
            fv = L.close_value(p, close, line=f["line"], price=f["price"])
            f.update(close_value=None if fv is None else round(fv, 4), ret=round(L.profit(L.result_of(p["side"], f["line"], v), f["price"]), 4))
        n += 1
    return n


def grade(args) -> dict:
    import model  # noqa: F401  (fails early when the environment is not set up)
    rows, _ = load_rows()
    actual = {(r["game"], r["ath"]): r["x"] for r in rows}
    played = {r["game"] for r in rows}
    out = {}
    for path in sorted((DATA / "paper").glob("*.json")):
        doc = json.loads(path.read_text())
        open_games = {p["game"] for p in doc["picks"] if not p.get("result")}
        if not open_games & played:
            continue
        closes, ready = {}, set()
        for g in open_games & played:
            raw = DATA / "raw" / f"{g}.json.gz"
            if raw.exists():
                d = L.read_gz(raw)
                closes[g] = L.main_lines(d["rows"], d["provider"])
                ready.add(g)
        n = grade_doc(doc, closes, actual, ready)
        if n:
            save_json(path, doc)
            out[doc["date"]] = n
    return dict(graded=out, **summary())


def summary() -> dict:
    docs = [json.loads(p.read_text()) for p in sorted((DATA / "paper").glob("*.json"))]
    ps = [dict(p, date=d["date"]) for d in docs for p in d["picks"]]
    settled = [p for p in ps if p.get("result") in ("win", "loss", "push")]
    closed = [p for p in settled if p.get("close_value") is not None]
    g = L.gate([p["close_value"] for p in closed], [p["game"] for p in closed], len({p["date"] for p in closed}),
               [p["ret"] for p in settled], [p["game"] for p in settled])
    res = [p["result"] for p in settled]
    out = dict(gate=g, picks=len(ps), open=sum(1 for p in ps if not p.get("result")), void=sum(1 for p in ps if p.get("result") == "void"),
               wins=res.count("win"), losses=res.count("loss"), pushes=res.count("push"), profit=round(sum(p["ret"] for p in settled) * STAKE, 2),
               claimed=round(sum(p["value"] for p in settled) / len(settled), 4) if settled else None)
    op = [p for p in closed if p.get("open_value") is not None]
    if op:
        out["value_of_opening_price"] = round(sum(p["open_value"] for p in op) / len(op), 4)
        out["value_of_morning_price"] = round(sum(p["close_value"] for p in op) / len(op), 4)
    fd = [p for p in closed if (p.get("fanduel") or {}).get("close_value") is not None]
    if fd:
        out["fanduel"] = dict(n=len(fd), fanduel=round(sum(p["fanduel"]["close_value"] for p in fd) / len(fd), 4),
                              draftkings=round(sum(p["close_value"] for p in fd) / len(fd), 4),
                              better_of_two=round(sum(max(p["close_value"], p["fanduel"]["close_value"]) if p["fanduel"]["value"] <= p["value"]
                                                      else p["fanduel"]["close_value"] for p in fd) / len(fd), 4))
    return out


def report(args):
    s = summary()
    if args.format == "json":
        return s
    g = s["gate"]
    text = [f"NBA props paper test: {g['status'].upper()} ({g['why']})",
            f"{s['wins']}-{s['losses']}" + (f"-{s['pushes']}" if s["pushes"] else "") + f" on {s['wins'] + s['losses'] + s['pushes']} graded picks, "
            f"{s['profit']:+.2f} units at 1 unit each; {s['open']} open, {s['void']} void"]
    if g["n"]:
        text.append(f"Value at the closing price {100 * g['close_value']:+.1f}% (t {g['close_t']:+.1f}, {g['n']} picks, {g['days']} days); "
                    f"return {100 * g['return']:+.1f}% +/- {196 * g['return_se']:.1f}; claimed {100 * s['claimed']:+.1f}%")
    if "fanduel" in s:
        f = s["fanduel"]
        text.append(f"FanDuel priced {f['n']}: worth {100 * f['fanduel']:+.1f}% there, {100 * f['draftkings']:+.1f}% at DraftKings")
    return "\n".join(text)


WORDS = {"pts+ast": "points + assists", "pts+reb": "points + rebounds", "reb+ast": "rebounds + assists",
         "pts+reb+ast": "points + rebounds + assists"}


def card(args) -> dict:
    """The ``propsTest`` field of the day's card."""
    day = args.date or dt.datetime.now(ET).date().isoformat()
    doc = json.loads((DATA / "paper" / f"{day}.json").read_text())
    s = summary()
    g = s["gate"]
    note = ("A paper test, not bets. DraftKings' first line for a player is often a bit off and drifts back by game time; these are the lines "
            "the model liked at " + dt.datetime.strptime(doc["at"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=dt.timezone.utc).astimezone(ET)
            .strftime("%-I:%M %p ET") + ". ")
    if g["n"]:
        note += (f"So far {s['wins']}\u2013{s['losses']} on paper; at DraftKings' closing price the picks were worth "
                 f"{100 * g['close_value']:+.1f}% on average ({g['n']} checked, {GATE_TEXT}).").replace("-", "\u2212", 1 if g["close_value"] < 0 else 0)
    else:
        note += f"No results yet ({GATE_TEXT})."
    minus = "\u2212"
    return dict(note=note, picks=[dict(player=p["player"], game=p["event"], bet=f"{p['side'].capitalize()} {p['line']:g} {WORDS.get(p['stat'], p['stat'])}",
                                       price=p["american"].replace("-", minus), fair=american(1 / p["p"]).replace("-", minus), start=p["start"])
                                  for p in doc["picks"]])


GATE_TEXT = f"it needs {L.GATE['min_closes']} over at least {L.GATE['min_days']} days"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("update")
    p.add_argument("--skip-older", action="store_true", help="leave the training seasons alone")
    p.add_argument("--today", action="store_true", help="also take today's finished games")
    p = sub.add_parser("picks")
    p.add_argument("--date")
    p.add_argument("--bar", type=float, default=BAR)
    p.add_argument("--lead", type=int, default=15, help="skip games starting within this many minutes")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("fanduel")
    p.add_argument("--date")
    p.add_argument("--credits", type=int, default=8)
    sub.add_parser("grade")
    p = sub.add_parser("card")
    p.add_argument("--date")
    p = sub.add_parser("report")
    p.add_argument("--format", choices=("md", "json"), default="md")
    args = ap.parse_args()
    out = {"update": update, "picks": picks, "fanduel": fanduel, "grade": grade, "card": card, "report": report}[args.cmd](args)
    print(out if isinstance(out, str) else json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
