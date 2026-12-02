"""DraftKings opening and closing lines plus final scores for every finished game in a date range (ESPN, no key).
usage: espn_lines.py <nba|ncaab> <YYYYMMDD from> <YYYYMMDD to> <out.jsonl>     (resumable; 4 polite workers)"""
import json, sys, time, threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from betlab.fetch import fetch_json, FetchError

SPORT = {"nba": "basketball/nba", "ncaab": "basketball/mens-college-basketball"}
league, d0, d1, out = sys.argv[1:5]
base = f"https://site.api.espn.com/apis/site/v2/sports/{SPORT[league]}"
lock = threading.Lock()

def get(url, tries=4):
    for i in range(tries):
        try:
            return fetch_json(url, timeout=30)[0]
        except FetchError as e:
            if i == tries - 1:
                raise
            time.sleep(1.5 * (i + 1))

def num(x):
    try:
        return float(str(x).replace("o", "").replace("u", "").replace("+", "").replace("EVEN", "100"))
    except (TypeError, ValueError):
        return None

def side(block, who):
    b = (block or {}).get(who) or {}
    return {k: {"line": num((b.get(k) or {}).get("line")), "odds": num((b.get(k) or {}).get("odds"))} for k in ("open", "close")}

def one(ev):
    eid = ev["id"]
    try:
        sm = get(f"{base}/summary?event={eid}")
    except FetchError as e:
        return {**ev, "error": str(e)[:120]}
    pc = [p for p in (sm.get("pickcenter") or []) if "draft" in ((p.get("provider") or {}).get("name") or "").lower()] or (sm.get("pickcenter") or [])
    if not pc:
        return {**ev, "lines": None}
    p = pc[0]
    return {**ev, "book": (p.get("provider") or {}).get("name"),
            "lines": {"spread_home": side(p.get("pointSpread"), "home"), "spread_away": side(p.get("pointSpread"), "away"),
                      "over": side(p.get("total"), "over"), "under": side(p.get("total"), "under"),
                      "ml_home": side(p.get("moneyline"), "home"), "ml_away": side(p.get("moneyline"), "away")}}

done = set()
try:
    for line in open(out):
        done.add(json.loads(line)["id"])
except FileNotFoundError:
    pass
a = date(int(d0[:4]), int(d0[4:6]), int(d0[6:])); b = date(int(d1[:4]), int(d1[4:6]), int(d1[6:]))
n = 0
with open(out, "a") as f, ThreadPoolExecutor(4) as ex:
    day = a
    while day <= b:
        ymd = day.strftime("%Y%m%d")
        try:
            sb = get(f"{base}/scoreboard?dates={ymd}&limit=400" + ("&groups=50" if league == "ncaab" else ""))
        except FetchError as e:
            print(ymd, "scoreboard failed", str(e)[:100], flush=True); day += timedelta(days=1); continue
        evs = []
        for e in sb.get("events", []):
            c = e["competitions"][0]
            if not c["status"]["type"].get("completed") or e["id"] in done:
                continue
            t = {x["homeAway"]: x for x in c["competitors"]}
            evs.append({"id": e["id"], "date": ymd, "start": e.get("date"), "neutral": bool(c.get("neutralSite")),
                        "season_type": (e.get("season") or {}).get("type"),
                        "home": t["home"]["team"].get("displayName"), "away": t["away"]["team"].get("displayName"),
                        "home_id": t["home"]["team"].get("id"), "away_id": t["away"]["team"].get("id"),
                        "home_pts": num(t["home"].get("score")), "away_pts": num(t["away"].get("score"))})
        for rec in ex.map(one, evs):
            f.write(json.dumps(rec) + "\n"); n += 1
        f.flush()
        print(ymd, len(evs), "games; total", n, flush=True)
        day += timedelta(days=1)
print("done", n, flush=True)
