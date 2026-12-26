"""The NBA prop model behind the paper test (needs numpy, scipy, scikit-learn and pyarrow; not part of ``betlab``).

It learns how a book's first line for a player tends to move by game time, from what was known before each game, and
turns that into a fair chance for today's lines.  Training target: the chance of the over at the closing price (corrected
for its lean toward overs) minus the chance the opening price implied.  Everything a line is compared with comes from
games that finished before it.
"""

from __future__ import annotations

import collections
import datetime as dt
import warnings
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import lines as L
import numpy as np
import pyarrow.parquet as pq
from scipy.stats import norm
from sklearn.ensemble import HistGradientBoostingRegressor

K = L.STATS
PARQUET = {"minutes": "minutes", "points": "points", "assists": "assists", "rebounds": "rebounds",
           "threes": "three_point_field_goals_made", "steals": "steals", "blocks": "blocks",
           "fg3a": "three_point_field_goals_attempted", "fga": "field_goals_attempted", "fta": "free_throws_attempted",
           "tov": "turnovers", "oreb": "offensive_rebounds"}
PARTS = {m: [K.index(s) for s in stats] for m, (_, stats) in L.MARKETS.items()}
SETTINGS = dict(max_iter=400, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=200, l2_regularization=20.0,
                early_stopping=False, random_state=0)
HALF_LIVES = (3, 10, 30)
# other lines of the same player that add up to this one
CROSS = {1: (((88, 1), (3, -1)), ((87, 1), (2, -1)), ((90, 1), (89, -1)), ((90, 1), (3, -1), (2, -1))),
         3: (((88, 1), (1, -1)), ((89, 1), (2, -1)), ((90, 1), (87, -1)), ((90, 1), (1, -1), (2, -1))),
         2: (((87, 1), (1, -1)), ((89, 1), (3, -1)), ((90, 1), (88, -1)), ((90, 1), (1, -1), (3, -1))),
         87: (((1, 1), (2, 1)), ((90, 1), (3, -1))), 88: (((1, 1), (3, 1)), ((90, 1), (2, -1))),
         89: (((3, 1), (2, 1)), ((90, 1), (1, -1))),
         90: (((1, 1), (3, 1), (2, 1)), ((88, 1), (2, 1)), ((87, 1), (3, 1)), ((89, 1), (1, 1)))}


def devig(o1: np.ndarray, o2: np.ndarray) -> np.ndarray:
    """No-vig chance of side 1 by the power method, for arrays."""
    q1, q2 = 1 / o1, 1 / o2
    lo, hi = np.full_like(q1, 0.5), np.full_like(q1, 3.0)
    for _ in range(50):
        k = (lo + hi) / 2
        up = q1 ** k + q2 ** k > 1
        lo, hi = np.where(up, k, lo), np.where(up, hi, k)
    return q1 ** k


def spread(market: np.ndarray, line: np.ndarray) -> np.ndarray:
    a = np.array([L.SPREAD[int(m)][0] for m in market])
    b = np.array([L.SPREAD[int(m)][1] for m in market])
    mu = np.maximum(line, 0.3)
    return np.sqrt(np.maximum(a * mu + b * mu * mu, 0.15))


def parquet_rows(path: Path) -> List[dict]:
    """Player-games from one season file of the sportsdataverse box scores."""
    cols = ["game_id", "athlete_id", "team_id", "opponent_team_id", "game_date_time", "season", "starter", "home_away",
            "athlete_position_abbreviation"] + list(PARQUET.values())
    out = []
    for r in pq.read_table(path, columns=cols).to_pylist():
        if r["minutes"] and r["minutes"] > 0:
            out.append(dict(game=int(r["game_id"]), ath=int(r["athlete_id"]), team=int(r["team_id"]), opp=int(r["opponent_team_id"]),
                            day=r["game_date_time"].timestamp() / 86400, season=int(r["season"]), start=bool(r["starter"]),
                            home=r["home_away"] == "home", pos=position(r["athlete_position_abbreviation"]),
                            x=[float(r[c] or 0) for c in PARQUET.values()]))
    return out


def position(text) -> int:
    return {"G": 0, "F": 1, "C": 2}.get((text or "F")[-1:], 1)


def history(rows: List[dict]) -> Dict[str, np.ndarray]:
    """What was known before every player-game.  Rows with ``future`` get features but teach the averages nothing."""
    rows = sorted(rows, key=lambda r: (r["day"], r["game"], r["team"]))
    n, nk = len(rows), len(K)
    X = np.array([r["x"] for r in rows], float)
    day = np.array([r["day"] for r in rows])
    gid, ath, team, opp, sea = (np.array([r[k] for r in rows]) for k in ("game", "ath", "team", "opp", "season"))
    start, home = (np.array([r[k] for r in rows], bool) for k in ("start", "home"))
    pos = np.array([r["pos"] for r in rows])
    future = np.array([bool(r.get("future")) for r in rows])
    E = np.full((n, 3, nk), np.nan)
    prev = np.full((n, 20), -1, int)
    since, starts = np.full(n, np.nan), np.full(n, np.nan)
    ng, ns = np.zeros(n, int), np.zeros(n, int)
    by = collections.defaultdict(list)
    for i in range(n):
        by[ath[i]].append(i)
    for ix in by.values():
        x = X[ix]
        for h, hl in enumerate(HALF_LIVES):
            w, s, W = 0.5 ** (1 / hl), np.zeros(nk), 0.0
            for j, i in enumerate(ix):
                if j:
                    E[i, h] = s / W
                s, W = s * w + x[j], W * w + 1
        w, s, W, c, last = 0.5 ** (1 / 8), 0.0, 0.0, 0, None
        for j, i in enumerate(ix):
            if last != sea[i]:
                c, last = 0, sea[i]
            ng[i], ns[i] = j, c
            c += 1
            if j:
                starts[i], since[i] = s / W, day[i] - day[ix[j - 1]]
            s, W = s * w + start[i], W * w + 1
            p = ix[max(0, j - 20):j][::-1]
            prev[i, :len(p)] = p
    # what each team allows, by position group and per possession, against the league
    games: Dict[Tuple[int, int], List[int]] = collections.OrderedDict()
    for i in range(n):
        games.setdefault((gid[i], team[i]), []).append(i)
    totals = {}
    for key, ix in games.items():
        x = X[ix]
        t = x.sum(0)
        grp = np.zeros((3, nk))
        np.add.at(grp, pos[ix], x)
        totals[key] = (t, t[K.index("fga")] + 0.44 * t[K.index("fta")] - t[K.index("oreb")] + t[K.index("tov")], grp)
    allowed, own, last_day, seen = {}, {}, {}, set()
    league, lw = None, 0.0
    w, wl = 0.5 ** (1 / 12), 0.5 ** (1 / 300)
    opp_ratio, opp_tot = np.full((n, nk), np.nan), np.full((n, nk), np.nan)
    pace, tpts, rest, orest = (np.full(n, np.nan) for _ in range(4))
    for (g, t), ix in games.items():
        o = opp[ix[0]]
        d = allowed.get(o)
        if d is not None and league is not None and lw > 40:
            lr = league[0] / league[1]
            r = (d[0] / d[1] * d[2] + lr * 6.0) / (d[2] + 6.0) / np.maximum(lr, 1e-9)
            for i in ix:
                opp_ratio[i] = r[pos[i]]
            lt = league[0].sum(0) / league[1]
            opp_tot[ix] = ((d[0].sum(0) / d[1] * d[2] + lt * 6.0) / (d[2] + 6.0)) / np.maximum(lt, 1e-9)
            a, b = own.get(t), own.get(o)
            if a and b:
                pace[ix] = (a[0] / a[1] + b[0] / b[1]) / 2 / (league[1] / lw)
                tpts[ix] = a[2] / a[1]
        if t in last_day:
            rest[ix] = day[ix[0]] - last_day[t]
        if o in last_day:
            orest[ix] = day[ix[0]] - last_day[o]
        if future[ix[0]]:
            continue
        seen.add((g, t))
        if (g, o) not in seen:
            continue
        for me, ot in ((t, o), (o, t)):
            tt, pp, grp = totals[(g, ot)]
            dd = allowed.get(me)
            allowed[me] = [grp.copy(), pp, 1.0] if dd is None else [dd[0] * w + grp, dd[1] * w + pp, dd[2] * w + 1]
            league = [grp.copy(), pp] if league is None else [league[0] * wl + grp, league[1] * wl + pp]
            lw = lw * wl + 1
            oo = own.get(ot)
            own[ot] = [pp, 1.0, tt[1]] if oo is None else [oo[0] * w + pp, oo[1] * w + 1, oo[2] * w + tt[1]]
            last_day[me] = day[ix[0]]
    # minutes of regular teammates who missed the team's previous game
    cur, reg, num, lastp = {}, collections.defaultdict(dict), collections.Counter(), {}
    lag, lagp = np.zeros(n), np.zeros(n)
    for (_, t), ix in games.items():
        num[t] += 1
        k = num[t]
        regular = {a: v for a, v in reg[t].items() if v[0] >= 22 and k - v[1] <= 16 and cur.get(a) == t}
        out = {a: v for a, v in regular.items() if a not in lastp.get(t, set())}
        for i in ix:
            lag[i] = sum(v[0] for a, v in out.items() if a != ath[i])
            lagp[i] = sum(v[0] for a, v in out.items() if a != ath[i] and v[2] == pos[i])
        if future[ix[0]]:
            continue
        for i in ix:
            v = reg[t].get(ath[i])
            reg[t][ath[i]] = [X[i, 0], k, pos[i]] if v is None else [v[0] * 0.88 + X[i, 0] * 0.12, k, pos[i]]
            cur[ath[i]] = t
        lastp[t] = {ath[i] for i in ix}
    return dict(X=X, E=E, prev=prev, since=since, ng=ng, ns=ns, st=starts, gid=gid, ath=ath, team=team, opp=opp, home=home, pos=pos,
                day=day, opp_ratio=opp_ratio, opp_tot=opp_tot, pace=pace, tpts=tpts, rest=rest, orest=orest, lag=lag, lagp=lagp)


# Columns of a table of lines.  ``ol, oo, ou`` is the line being priced (the opener in training, the current price
# today); ``cl, co, cu`` the closing line, empty for games not played yet.
COLS = ("season", "game", "ath", "mkt", "act", "ol", "oo", "ou", "cl", "co", "cu")


def features(A: np.ndarray, H: Dict[str, np.ndarray], game_lines: Dict[int, Tuple[float, float]]):
    """Feature matrix for the lines in A.  Returns (names, matrix, meta)."""
    row = {(int(g), int(a)): i for i, (g, a) in enumerate(zip(H["gid"], H["ath"]))}
    idx = np.array([row.get((int(g), int(a)), -1) for g, a in zip(A[:, 1], A[:, 2])])
    ok = (idx >= 0) & np.isfinite(A[:, 5])
    a, i, m = A[ok], idx[ok], A[ok, 3].astype(int)
    X, E, n = H["X"], H["E"], int(ok.sum())
    p, line, sd = devig(a[:, 6], a[:, 7]), a[:, 5], spread(m, a[:, 5])
    mu = line + norm.ppf(p) * sd

    def summed(arr):
        out = np.zeros(n)
        for t, ps in PARTS.items():
            k = m == t
            out[k] = arr[k][:, ps].sum(1)
        return out

    e3, e10, e30 = (summed(E[i][:, h]) for h in range(3))
    m3, m10, m30 = (E[i][:, h, 0] for h in range(3))
    proj = (0.35 * m3 + 0.4 * m10 + 0.25 * m30) * (0.6 * e30 / np.maximum(m30, 3) + 0.4 * e10 / np.maximum(m10, 3))
    ratio, pace = np.nan_to_num(H["opp_ratio"][i], nan=1.0), np.nan_to_num(H["pace"][i], nan=1.0)
    w, last = np.zeros(n), np.full((n, 20), np.nan)
    pv = H["prev"][i]
    for t, ps in PARTS.items():
        k = m == t
        base = E[i][k][:, 1][:, ps]
        w[k] = (base * ratio[k][:, ps]).sum(1) / np.maximum(base.sum(1), 1e-6)
        last[k] = X[pv[k]][:, :, ps].sum(2)
    last = np.where(pv >= 0, last, np.nan)
    over = np.where(np.isfinite(last), last > line[:, None], np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")          # first games: nothing to average yet
        h10, h20, med = np.nanmean(over[:, :10], 1), np.nanmean(over, 1), np.nanmedian(last, 1)
    implied: Dict[tuple, dict] = {}
    for g, at, t, v in zip(a[:, 1], a[:, 2], m, mu):
        implied.setdefault((g, at), {})[t] = v
    cross = np.full(n, np.nan)
    for j, (g, at, t) in enumerate(zip(a[:, 1], a[:, 2], m)):
        d = implied[(g, at)]
        v = [sum(d[q] * c for q, c in f) for f in CROSS.get(t, ()) if all(q in d for q, _ in f)]
        if v:
            cross[j] = sum(v) / len(v)
    home = H["home"][i]
    G = np.array([game_lines.get(int(g), (np.nan, np.nan)) for g in a[:, 1]], float)
    spr, tot = np.where(home, G[:, 0], -G[:, 0]), G[:, 1]
    itt, ot = tot / 2 - spr / 2, H["opp_tot"][i]

    def z(v):
        return (v - mu) / sd

    zopp = z(proj * w * pace)
    day, team, opp = H["day"][i], H["team"][i], H["opp"][i]
    # closing lines of the player's earlier games this season
    cok = np.isfinite(a[:, 8])
    muc = np.full(n, np.nan)
    muc[cok] = a[cok, 8] + norm.ppf(devig(a[cok, 9], a[cok, 10])) * sd[cok]
    P = np.full((n, 5), np.nan)
    P[:, 4] = 0
    seen = collections.defaultdict(list)
    for j in np.argsort(day, kind="stable"):
        h = seen[(a[j, 2], m[j], a[j, 0])]
        if h:
            P[j] = ((h[-1][0] - mu[j]) / sd[j], (np.mean([x[0] for x in h[-3:]]) - mu[j]) / sd[j],
                    (np.mean([x[0] for x in h[-8:]]) - mu[j]) / sd[j], min(day[j] - h[-1][1], 30), min(len(h), 20))
        if np.isfinite(muc[j]):
            h.append((muc[j], day[j]))
    # where the teammates' and opponents' lines for the same stat sit against their projections
    slate = collections.defaultdict(list)
    for j in range(n):
        if np.isfinite(zopp[j]):
            slate[(a[j, 1], team[j], m[j])].append(j)
    agg = {k: (sum(zopp[v]), len(v), np.nansum(P[v, 1]), int(np.isfinite(P[v, 1]).sum())) for k, v in slate.items()}
    S = np.full((n, 3), np.nan)
    for j in range(n):
        s, o = agg.get((a[j, 1], team[j], m[j])), agg.get((a[j, 1], opp[j], m[j]))
        mine = np.isfinite(zopp[j])
        if s and s[1] - mine > 0:
            S[j, 0] = (s[0] - (zopp[j] if mine else 0)) / (s[1] - mine)
        if s:
            q = np.isfinite(P[j, 1])
            if s[3] - q > 0:
                S[j, 1] = (s[2] - (P[j, 1] if q else 0)) / (s[3] - q)
        if o:
            S[j, 2] = o[0] / o[1]
    f = {"p": p, "logit": np.log(p / (1 - p)), "mkt": m.astype(float), "line": line, "mu": mu, "margin": 1 / a[:, 6] + 1 / a[:, 7] - 1,
         "z3": z(e3), "z10": z(e10), "z30": z(e30), "zproj": z(proj), "zprojopp": zopp, "zmed": z(med), "zcross": z(cross),
         "h10": h10 - p, "h20": h20 - p, "mtrend": m3 / np.maximum(m30, 3) - 1, "m10": m10, "since": np.minimum(H["since"][i], 40),
         "ng": np.minimum(H["ng"][i], 200), "ns": H["ns"][i], "st": H["st"][i], "home": home * 1.0,
         "rest": np.minimum(H["rest"][i], 8), "orest": np.minimum(H["orest"][i], 8), "lag": H["lag"][i], "lagp": H["lagp"][i],
         "spr": spr, "aspr": abs(spr), "tot": tot, "itt": itt, "ittrel": itt / np.maximum(H["tpts"][i], 80), "oppw": w, "pace": pace,
         "o3a": ot[:, K.index("fg3a")], "ofta": ot[:, K.index("fta")], "ofga": ot[:, K.index("fga")],
         "opp3r": ratio[:, K.index("fg3a")], "oppftr": ratio[:, K.index("fta")], "ostl": ot[:, K.index("steals")], "pos": H["pos"][i] * 1.0,
         "zprev1": P[:, 0], "zprev3": P[:, 1], "zprev8": P[:, 2], "prevdays": P[:, 3], "nprev": P[:, 4],
         "zteam": S[:, 0], "zteamprev": S[:, 1], "zopp": S[:, 2]}
    names = list(f)
    meta = dict(rows=np.where(ok)[0], season=a[:, 0], game=a[:, 1], ath=a[:, 2], mkt=m, act=a[:, 4], line=line, over=a[:, 6], under=a[:, 7],
                sd=sd, p=p, day=day, team=team, opp=opp, e30=e30, muc=muc, cl=a[:, 8], co=a[:, 9], cu=a[:, 10])
    return names, np.column_stack([f[k] for k in names]).astype(np.float32), meta


def fair_at_close(meta) -> np.ndarray:
    """Corrected chance, at the closing price, of the over at the line being priced (nan without a close)."""
    q, ok = np.full(len(meta["line"]), np.nan), np.isfinite(meta["cl"])
    p = devig(meta["co"][ok], meta["cu"][ok])
    tilt = np.array([L.CLOSE_TILT[int(m)] for m in meta["mkt"][ok]])
    p = 1 / (1 + np.exp(-(L.CLOSE_SLOPE * np.log(p / (1 - p)) + tilt)))
    q[ok] = norm.cdf((meta["cl"][ok] + norm.ppf(p) * meta["sd"][ok] - meta["line"][ok]) / meta["sd"][ok])
    return q


def fit(names: Sequence[str], M: np.ndarray, meta, use: np.ndarray):
    """Fit on the lines selected by ``use`` (they need a closing price).  Returns a function: (matrix, p) -> chance of the over."""
    q = fair_at_close(meta)
    k = use & np.isfinite(q) & (abs(q - meta["p"]) < 0.2)
    Z = M[k].copy()
    Z[:, np.isnan(Z).all(0)] = 0
    reg = HistGradientBoostingRegressor(categorical_features=[list(names).index("mkt")], **SETTINGS).fit(Z, (q - meta["p"])[k])
    return lambda Q, p: np.clip(p + reg.predict(Q), 0.02, 0.98)


def choose(prob: np.ndarray, meta, bar: float = 0.02) -> List[dict]:
    """The best line of each player in each game, where the better side is worth at least ``bar`` per $1 at its price."""
    eo, eu = prob * meta["over"] - 1, (1 - prob) * meta["under"] - 1
    over, ev = eo >= eu, np.maximum(eo, eu)
    out, taken = [], set()
    for j in np.argsort(-ev, kind="stable"):
        if ev[j] < bar:
            break
        key = (int(meta["game"][j]), int(meta["ath"][j]))
        if key in taken:
            continue
        taken.add(key)
        out.append(dict(index=int(j), game=key[0], athlete=key[1], market=int(meta["mkt"][j]), side="over" if over[j] else "under",
                        line=float(meta["line"][j]), price=float(meta["over"][j] if over[j] else meta["under"][j]),
                        p=float(prob[j] if over[j] else 1 - prob[j]), value=float(ev[j]), average=float(meta["e30"][j])))
    return out


def utc_day(iso: str) -> float:
    return dt.datetime.strptime(iso, "%Y-%m-%dT%H:%MZ").replace(tzinfo=dt.timezone.utc).timestamp() / 86400
