"""Early lines vs recent form: see DESIGN.txt (pre-set).  usage: form_test.py <nba|ncaab> <file.jsonl> [label]"""
import json, math, random, statistics as st, sys
from collections import defaultdict, deque
from betlab.clv import clv_spread_points, clv_total_points, summarize
from betlab.odds import american_to_decimal

sport, path = sys.argv[1], sys.argv[2]
label = sys.argv[3] if len(sys.argv) > 3 else path
SIG = {"nba": (12.0, 18.0, "NBA"), "ncaab": (10.5, 15.0, "NCAAB")}[sport]
K, MINK, THR = 5, 3, 5.0

def g(r, a, k, f):
    return (((r.get("lines") or {}).get(a) or {}).get(k) or {}).get(f)

rows = [json.loads(l) for l in open(path)]
rows = [r for r in rows if r.get("season_type") == 2 and r.get("home_pts") is not None and r.get("away_pts") is not None]
full = lambda r: all(g(r, a, k, "line") is not None for a in ("over", "spread_home") for k in ("open", "close"))
rows.sort(key=lambda r: (r["date"], r["id"]))
tot_hist = defaultdict(lambda: deque(maxlen=K)); side_hist = defaultdict(lambda: deque(maxlen=K))
games = []
day, pending = None, []
def flush():
    for r in pending:
        if g(r, "over", "close", "line") is None or g(r, "spread_home", "close", "line") is None:
            continue
        total = r["home_pts"] + r["away_pts"]; margin = r["home_pts"] - r["away_pts"]
        ct, cs = g(r, "over", "close", "line"), g(r, "spread_home", "close", "line")
        for t in (r["home_id"], r["away_id"]):
            tot_hist[t].append(total - ct)
        side_hist[r["home_id"]].append(margin + cs); side_hist[r["away_id"]].append(-margin - cs)
for r in rows:
    if r["date"] != day:
        flush(); pending = []; day = r["date"]
    pending.append(r)
    if not full(r):
        continue
    h, a = r["home_id"], r["away_id"]
    x = {"r": r}
    if len(tot_hist[h]) >= MINK and len(tot_hist[a]) >= MINK:
        x["S_total"] = (st.mean(tot_hist[h]) + st.mean(tot_hist[a])) / 2
    if len(side_hist[h]) >= MINK and len(side_hist[a]) >= MINK:
        x["S_side"] = st.mean(side_hist[h]) - st.mean(side_hist[a])
    games.append(x)

def ols(xs, ys):
    n = len(xs); mx, my = st.mean(xs), st.mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs); sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    b = sxy / sxx; a = my - b * mx
    res = [y - a - b * x for x, y in zip(xs, ys)]
    se = math.sqrt(sum(e * e for e in res) / (n - 2) / sxx)
    r2 = 1 - sum(e * e for e in res) / sum((y - my) ** 2 for y in ys)
    return b, se, b / se, r2, n

def price(v, default=-110.0):
    return default if v is None else v

def tot_bet(r, side):
    ol = g(r, "over", "open", "line"); cl = g(r, "over", "close", "line")
    bp = price(g(r, side, "open", "odds"))
    ev = clv_total_points(ol, bp, side, cl, price(g(r, "over", "close", "odds")), price(g(r, "under", "close", "odds")), SIG[1])["clv_ev"]
    total = r["home_pts"] + r["away_pts"]
    res = 0 if total == ol else (1 if (total > ol) == (side == "over") else -1)
    return ev, res, american_to_decimal(bp), (cl - ol) if side == "over" else (ol - cl)

def side_bet(r, who):
    other = "away" if who == "home" else "home"
    ol = g(r, f"spread_{who}", "open", "line"); cl = g(r, f"spread_{who}", "close", "line")
    if ol is None or cl is None:
        return None
    bp = price(g(r, f"spread_{who}", "open", "odds"))
    ev = clv_spread_points(ol, bp, cl, price(g(r, f"spread_{who}", "close", "odds")), price(g(r, f"spread_{other}", "close", "odds")), SIG[0], SIG[2])["clv_ev"]
    m = (r["home_pts"] - r["away_pts"]) * (1 if who == "home" else -1)
    res = 0 if m + ol == 0 else (1 if m + ol > 0 else -1)
    return ev, res, american_to_decimal(bp), ol - cl

def report(name, bets):
    bets = [b for b in bets if b is not None]
    if not bets:
        print(f"  {name}: no bets"); return None
    s = summarize([b[0] for b in bets])
    w = sum(b[1] == 1 for b in bets); l = sum(b[1] == -1 for b in bets); p = sum(b[1] == 0 for b in bets)
    pnl = [(b[2] - 1) if b[1] == 1 else (-1 if b[1] == -1 else 0) for b in bets]
    roi = st.mean(pnl)
    rnd = random.Random(7); boots = sorted(st.mean(rnd.choices(pnl, k=len(pnl))) for _ in range(2000))
    pts = st.mean(b[3] for b in bets)
    print(f"  {name}: n={s['n']}  value at close {100*s['mean']:+.2f}% (t {s['t']:+.2f}, {100*s['share_positive']:.0f}% positive, line moved {pts:+.2f} pts our way)"
          f"  | results {w}-{l}-{p}, ROI {100*roi:+.1f}% [{100*boots[49]:+.1f}, {100*boots[1949]:+.1f}]")
    return s

print(f"== {label}: {len(rows)} regular-season games, {len(games)} with opening and closing lines")
dt = [g(x["r"], "over", "close", "line") - g(x["r"], "over", "open", "line") for x in games]
ds = [g(x["r"], "spread_home", "open", "line") - g(x["r"], "spread_home", "close", "line") for x in games]   # + = moved toward home
print(f"  total: mean |move| {st.mean(abs(v) for v in dt):.2f} pts, moved 2+ pts in {100*sum(abs(v)>=2 for v in dt)/len(dt):.0f}%, mean signed {st.mean(dt):+.2f}")
print(f"  spread: mean |move| {st.mean(abs(v) for v in ds):.2f} pts, moved 1+ pt in {100*sum(abs(v)>=1 for v in ds)/len(ds):.0f}%, mean toward home {st.mean(ds):+.2f}")
T = [x for x in games if "S_total" in x]; S = [x for x in games if "S_side" in x]
b, se, t, r2, n = ols([x["S_total"] for x in T], [g(x["r"], "over", "close", "line") - g(x["r"], "over", "open", "line") for x in T])
print(f"  slope, total move on total form: {b:+.4f} pts per pt (t {t:+.2f}, R2 {r2:.4f}, n {n})")
b, se, t, r2, n = ols([x["S_side"] for x in S], [g(x["r"], "spread_home", "open", "line") - g(x["r"], "spread_home", "close", "line") for x in S])
print(f"  slope, spread move toward home on side form: {b:+.4f} pts per pt (t {t:+.2f}, R2 {r2:.4f}, n {n})")
print(" pre-set rules:")
report("T+  Over when total form >= +5 ", [tot_bet(x["r"], "over") for x in T if x["S_total"] >= THR])
report("T-  Under when total form <= -5", [tot_bet(x["r"], "under") for x in T if x["S_total"] <= -THR])
report("S+  home when side form >= +5  ", [side_bet(x["r"], "home") for x in S if x["S_side"] >= THR])
report("S-  away when side form <= -5  ", [side_bet(x["r"], "away") for x in S if x["S_side"] <= -THR])
print(" blind (descriptive):")
report("always over ", [tot_bet(x["r"], "over") for x in games]); report("always under", [tot_bet(x["r"], "under") for x in games])
report("always home ", [side_bet(x["r"], "home") for x in games]); report("always away ", [side_bet(x["r"], "away") for x in games])
fav = lambda r: "home" if g(r, "spread_home", "open", "line") < 0 else "away"
report("always favourite", [side_bet(x["r"], fav(x["r"])) for x in games if g(x["r"], "spread_home", "open", "line") != 0])
report("always underdog ", [side_bet(x["r"], "away" if fav(x["r"]) == "home" else "home") for x in games if g(x["r"], "spread_home", "open", "line") != 0])
