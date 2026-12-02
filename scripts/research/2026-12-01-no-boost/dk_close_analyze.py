"""Morning-scan rows against DraftKings' OWN closing market: does a morning price better than the exchange hold up?"""
import json, math, statistics as st, sys, collections
from betlab.clv import clv_from_prices, clv_spread_points, clv_total_points
from betlab.odds import american_to_decimal

rows = json.load(open("rows_gap.json"))
games = {}
for l in open("dkclose_games.jsonl"):
    d = json.loads(l); games[d["key"]] = d
SIG = {"nba": (12.0, 18.0), "ncaaf": (15.5, 13.0), "nfl": (13.5, 10.0)}
def gl(g, a, f): return (((g.get("lines") or {}).get(a) or {}).get("close") or {}).get(f)
def price(s): return float(str(s).replace("+", ""))
out = []; why = collections.Counter()
for r in rows:
    g = games.get(f"{r['league']}|{r['game']}|{r['start']}")
    if not g or not g.get("lines"):
        why["no closing data"] += 1; continue
    bet = price(r["price"]); lg = r["league"]; m = r["market"]; side = r["side"]
    try:
        if m == "moneyline":
            a, b = gl(g, f"ml_{side}", "odds"), gl(g, "ml_away" if side == "home" else "ml_home", "odds")
            if a is None or b is None: why["no closing price"] += 1; continue
            v = clv_from_prices(bet, a, b)["clv_ev"]; moved = None
        elif m == "spread":
            other = "away" if side == "home" else "home"
            cl, a, b = gl(g, f"spread_{side}", "line"), gl(g, f"spread_{side}", "odds"), gl(g, f"spread_{other}", "odds")
            if cl is None or a is None or b is None: why["no closing price"] += 1; continue
            moved = r["line"] - cl
            if abs(moved) < 1e-9: v = clv_from_prices(bet, a, b)["clv_ev"]
            elif lg in SIG: v = clv_spread_points(r["line"], bet, cl, a, b, SIG[lg][0], lg.upper())["clv_ev"]
            else: why["hockey line moved"] += 1; continue
        else:
            cl, a, b = gl(g, "over", "line"), gl(g, "over", "odds"), gl(g, "under", "odds")
            if cl is None or a is None or b is None: why["no closing price"] += 1; continue
            moved = (cl - r["line"]) if side == "over" else (r["line"] - cl)
            if abs(moved) < 1e-9: v = clv_from_prices(bet, a if side == "over" else b, b if side == "over" else a)["clv_ev"]
            elif lg in SIG: v = clv_total_points(r["line"], bet, side, cl, a, b, SIG[lg][1])["clv_ev"]
            else: why["hockey line moved"] += 1; continue
    except Exception as e:
        why[type(e).__name__] += 1; continue
    res = None
    if g.get("completed") and g.get("home_pts") is not None:
        hp, ap = g["home_pts"], g["away_pts"]
        if m == "moneyline": res = 1 if (hp > ap) == (side == "home") else -1
        elif m == "spread":
            mg = (hp - ap) * (1 if side == "home" else -1) + r["line"]; res = 0 if mg == 0 else (1 if mg > 0 else -1)
        else:
            tt = hp + ap - r["line"]; tt = tt if side == "over" else -tt; res = 0 if tt == 0 else (1 if tt > 0 else -1)
    out.append({**{k: r[k] for k in ("league", "as_of", "game", "start", "market", "side", "label", "line", "price", "decimal", "p_mid", "ev_mid", "ev_low", "liquid", "exact", "hours_to_start", "volume")},
                "gap": r.get("_gap"), "clv_dk": v, "moved": moved, "res": res})
json.dump(out, open("dkclose_rows.json", "w"))
print(len(rows), "rows;", len(out), "with DraftKings' close;", dict(why))
good = [x for x in out if x["liquid"] and x["exact"]]
def show(name, xs):
    if len(xs) < 2: print(f"  {name}: n={len(xs)}"); return
    v = [x["clv_dk"] for x in xs]; m = st.mean(v); sd = st.stdev(v); t = m / (sd / math.sqrt(len(v)))
    em = st.mean(x["ev_mid"] for x in xs)
    rr = [x for x in xs if x["res"] is not None]
    pnl = [(x["decimal"] - 1) if x["res"] == 1 else (-1 if x["res"] == -1 else 0) for x in rr]
    w = sum(x["res"] == 1 for x in rr); l = sum(x["res"] == -1 for x in rr)
    print(f"  {name}: n={len(xs)}  morning vs exchange {100*em:+.2f}%  ->  at DraftKings' close {100*m:+.2f}% (t {t:+.2f}, {100*sum(a > 0 for a in v)/len(v):.0f}% positive, median {100*st.median(v):+.2f}%)  | results {w}-{l}, ROI {100*st.mean(pnl):+.1f}%")
print("by how the morning price compared with the exchange (liquid, exact rows):")
for lo, hi, name in ((-1, -0.06, "6%+ worse"), (-0.06, -0.03, "3-6% worse"), (-0.03, 0, "0-3% worse"), (0, 0.01, "0-1% better"), (0.01, 1, "1%+ better")):
    show(name, [x for x in good if lo <= x["ev_mid"] < hi])
xs = good; n = len(xs); mx = st.mean(x["ev_mid"] for x in xs); my = st.mean(x["clv_dk"] for x in xs)
sxx = sum((x["ev_mid"] - mx) ** 2 for x in xs); b = sum((x["ev_mid"] - mx) * (x["clv_dk"] - my) for x in xs) / sxx; a = my - b * mx
se = math.sqrt(sum((x["clv_dk"] - a - b * x["ev_mid"]) ** 2 for x in xs) / (n - 2) / sxx)
print(f"slope of value at DK close on morning value vs exchange: {b:.3f} (t {b/se:.1f}, n {n}); intercept {100*a:+.2f}%")
print("the 1%+ group by league and lead time:")
top = [x for x in good if x["ev_mid"] >= 0.01]
for lg in ("nba", "nhl", "ncaaf", "nfl"): show(lg, [x for x in top if x["league"] == lg])
show("lead under 12 h", [x for x in top if x["hours_to_start"] is not None and x["hours_to_start"] < 12]); show("lead 12 h+", [x for x in top if x["hours_to_start"] is not None and x["hours_to_start"] >= 12])
for mk in ("moneyline", "spread", "total"): show(mk, [x for x in top if x["market"] == mk])
for x in sorted(top, key=lambda x: x["as_of"]):
    print("     ", x["as_of"][:10], x["league"], x["label"], x["price"], "lead", x["hours_to_start"], "h | morning", round(100*x["ev_mid"], 1), "% -> DK close", round(100*x["clv_dk"], 1), "% | line moved", x["moved"], "| result", x["res"])
