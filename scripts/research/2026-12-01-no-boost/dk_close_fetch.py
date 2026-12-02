"""Every morning-scan row against DraftKings' OWN closing line (ESPN), as an independent check of the exchange-based result.
usage: dkclose.py <rows_gap.json> <games_out.jsonl>     (fetches one ESPN summary per game; resumable)"""
import json, sys, time
from concurrent.futures import ThreadPoolExecutor
from betlab import kalshi as K
from betlab.fetch import espn, fetch_json, FetchError

rows = json.load(open(sys.argv[1])); out = sys.argv[2]

def get(url, tries=4):
    for i in range(tries):
        try:
            return fetch_json(url, timeout=30)[0]
        except FetchError:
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

# 1. event ids: one scoreboard per (league, ET date)
need = {}
for r in rows:
    kick = K._dt(r["start"])
    need.setdefault((r["league"], kick.astimezone(K._eastern()).strftime("%Y%m%d")), set()).add((r["game"], r["start"]))
ids = {}
for (lg, ymd), games in sorted(need.items()):
    try:
        sb = get(K.scoreboard_url(lg, ymd))
    except FetchError as e:
        print(lg, ymd, "scoreboard failed", str(e)[:80], flush=True); continue
    for g in K.espn_games(sb):
        if (g["label"], g["start"]) in games:
            ids[(lg, g["label"], g["start"])] = g["event_id"]
print(len(ids), "games matched of", sum(len(v) for v in need.values()), flush=True)

done = set()
try:
    for line in open(out):
        done.add(json.loads(line)["key"])
except FileNotFoundError:
    pass

def one(item):
    (lg, label, start), eid = item
    key = f"{lg}|{label}|{start}"
    try:
        sm = get(espn.summary_url(lg, eid))
    except FetchError as e:
        return {"key": key, "error": str(e)[:100]}
    comp = ((sm.get("header") or {}).get("competitions") or [{}])[0]
    t = {c.get("homeAway"): c for c in comp.get("competitors", [])}
    pc = [p for p in (sm.get("pickcenter") or []) if "draft" in ((p.get("provider") or {}).get("name") or "").lower()] or (sm.get("pickcenter") or [])
    rec = {"key": key, "event_id": eid, "completed": bool(((comp.get("status") or {}).get("type") or {}).get("completed")),
           "home_pts": num((t.get("home") or {}).get("score")), "away_pts": num((t.get("away") or {}).get("score"))}
    if pc:
        p = pc[0]
        rec["lines"] = {"spread_home": side(p.get("pointSpread"), "home"), "spread_away": side(p.get("pointSpread"), "away"),
                        "over": side(p.get("total"), "over"), "under": side(p.get("total"), "under"),
                        "ml_home": side(p.get("moneyline"), "home"), "ml_away": side(p.get("moneyline"), "away")}
    return rec

todo = [(k, v) for k, v in ids.items() if f"{k[0]}|{k[1]}|{k[2]}" not in done]
with open(out, "a") as f, ThreadPoolExecutor(4) as ex:
    for i, rec in enumerate(ex.map(one, todo)):
        f.write(json.dumps(rec) + "\n")
        if i % 100 == 0:
            f.flush(); print(i, "of", len(todo), flush=True)
print("done", len(todo), flush=True)
