"""Opening lines against a team-ratings model: see DESIGN.txt, designs 2 and 3 (pre-set).
usage: ratings_test.py <nba|ncaab> [<YYYY-MM-DD from> <YYYY-MM-DD to>]     (design 3: ncaab 2026-12-01 2026-12-31)"""
import json, os, sys
from betlab.backtest import BacktestConfig, run_backtest
from betlab.ratings import KalmanRatings, RatingParams

sport = sys.argv[1]
HERE = os.path.dirname(os.path.abspath(__file__))
P = {"nba": dict(hca=2.2, sigma=12.0, sigma_t=18.0, b2b_penalty=1.5), "ncaab": dict(hca=3.0, sigma=10.5, sigma_t=15.0, b2b_penalty=0.0)}[sport]
params = RatingParams(q=0.05, v0=12.0, rho=0.6, mu_new=0.0, v_new=20.0, cap=2.5, q_t=0.05, v0_t=15.0, rho_t=0.6, vL0=5.0, qL=0.05,
                      playoff_hca_extra=0.0, var_halflife=None, var_halflife_total=100.0, **P)

def g(r, a, k, f):
    return (((r.get("lines") or {}).get(a) or {}).get(k) or {}).get(f)

games, lines = [], []
for season, f in ((2026, f"{sport}_2026.jsonl"), (2027, f"{sport}_2027.jsonl")):
    for l in open(os.path.join(HERE, f)):
        r = json.loads(l)
        if r.get("season_type") != 2 or r.get("home_pts") is None or r.get("away_pts") is None:
            continue
        d = f"{r['date'][:4]}-{r['date'][4:6]}-{r['date'][6:]}"
        games.append({"game_id": r["id"], "season": season, "date": d, "home": r["home"], "away": r["away"],
                      "home_pts": r["home_pts"], "away_pts": r["away_pts"], "neutral": int(bool(r.get("neutral"))), "season_type": "regular"})
        if all(g(r, a, k, "line") is not None for a in ("over", "spread_home") for k in ("open", "close")):
            row = {"game_id": r["id"], "date": d, "season_type": "regular"}
            for k in ("open", "close"):
                row[f"spread_home_{k}"] = g(r, "spread_home", k, "line")
                row[f"spread_price_home_{k}"] = g(r, "spread_home", k, "odds") or -110.0
                row[f"spread_price_away_{k}"] = g(r, "spread_away", k, "odds") or -110.0
                row[f"total_{k}"] = g(r, "over", k, "line")
                row[f"over_price_{k}"] = g(r, "over", k, "odds") or -110.0
                row[f"under_price_{k}"] = g(r, "under", k, "odds") or -110.0
            lines.append(row)
print(f"== {sport.upper()}: {len(games)} games for the ratings, {len(lines)} with opening and closing lines", flush=True)
fac = lambda: KalmanRatings(params)
WEIGHTS = (("A profile weights (0.15 / 0.20)", {"spread": 0.15, "total": 0.20}), ("B weight 0.35", {"spread": 0.35, "total": 0.35}), ("C raw model", None))
PERIODS = (("discovery 2025-26 from Jan 1", "2026-01-01", "2026-04-20"), ("check 2026-27 to Nov 30", "2026-11-01", "2026-11-30"))
if len(sys.argv) == 4:
    PERIODS = ((f"{sys.argv[2]} to {sys.argv[3]}", sys.argv[2], sys.argv[3]),)
out = {}
for wname, mw in WEIGHTS:
    for pname, start, end in PERIODS:
        cfg = BacktestConfig(markets=("spread", "total"), price_at="open", min_ev=0.02, flat_stake_pct=0.01, sport=sport.upper(),
                             start=start, end=end, clv_margin_sigma=P["sigma"], clv_total_sigma=P["sigma_t"], model_weights=mw,
                             model_weight=None)
        res = run_backtest(games, lines, fac, cfg, configs_tried=12)
        out[f"{wname} | {pname}"] = res.summary
        for mkt in ("spread", "total"):
            b = [x for x in res.bets if x["market"] == mkt]
            if not b:
                print(f"  {wname} | {pname} | {mkt}: no bets", flush=True); continue
            clv = [x["clv_ev"] for x in b if x.get("clv_ev") is not None]
            n = len(clv); m = sum(clv) / n if n else float("nan")
            sd = (sum((v - m) ** 2 for v in clv) / (n - 1)) ** 0.5 if n > 1 else float("nan")
            t = m / (sd / n ** 0.5) if n > 1 and sd > 0 else float("nan")
            w = sum(x["result"] == "win" for x in b); l_ = sum(x["result"] == "loss" for x in b); p_ = sum(x["result"] == "push" for x in b)
            staked = sum(x["stake"] for x in b); pnl = sum(x["pnl"] for x in b)
            print(f"  {wname} | {pname} | {mkt}: bets {len(b)}  value at close {100*m:+.2f}% (t {t:+.2f})  | results {w}-{l_}-{p_}, ROI {100*pnl/staked:+.1f}%", flush=True)
json.dump(out, open(os.path.join(HERE, f"ratings_{sport}.json"), "w"), indent=1, default=str)
