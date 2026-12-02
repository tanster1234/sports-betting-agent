"""Tonight's main lines: best price at DK+FD vs at all NC books in the feed, against Pinnacle's power no-vig price at the same line."""
import json, sys, collections
from datetime import datetime, timezone
from betlab.odds import american_to_decimal, devig_american

d = json.load(open(sys.argv[1])); pulled = datetime.fromisoformat(d["pulled_at"])
TWO = ("draftkings", "fanduel")
res = {}
for sp in ("nba", "nhl", "ncaab"):
    rows = [r for r in d.get(sp, []) if r.get("price") is not None]
    # pregame only
    rows = [r for r in rows if datetime.fromisoformat(r["commence_time"].replace("Z", "+00:00")) > pulled]
    pin = {}
    by_pair = collections.defaultdict(list)
    for r in rows:
        if r["book"] == "pinnacle":
            pt = abs(r["point"]) if (r["market"] == "spreads" and r["point"] is not None) else r["point"]
            by_pair[(r["event_id"], r["market"], pt)].append(r)
    for k, v in by_pair.items():
        if len(v) != 2:
            continue
        if v[0]["market"] == "spreads" and v[0]["point"] != -v[1]["point"]:
            continue
        fair = devig_american([v[0]["price"], v[1]["price"]], "power")
        for r, p in zip(v, fair):
            pin[(r["event_id"], r["market"], r["name"], r["point"])] = p
    best = collections.defaultdict(dict)          # selection -> {book: ev}
    for r in rows:
        if r["book"] == "pinnacle":
            continue
        k = (r["event_id"], r["market"], r["name"], r["point"])
        if k in pin:
            best[k][r["book"]] = pin[k] * american_to_decimal(r["price"]) - 1.0
    sel = []
    for k, evs in best.items():
        two = max((e for b, e in evs.items() if b in TWO), default=None)
        allb = max(evs.values())
        sel.append({"k": k, "two": two, "all": allb, "best_book": max(evs, key=evs.get), "n_books": len(evs), "p": pin[k]})
    res[sp] = sel
    n = len(sel); n2 = [s for s in sel if s["two"] is not None]
    def cnt(key, thr): return sum(1 for s in sel if s[key] is not None and s[key] >= thr)
    mean = lambda xs: sum(xs) / len(xs) if xs else float("nan")
    print(f"{sp}: {len({s['k'][0] for s in sel})} games, {n} same-line selections; books/selection avg {mean([s['n_books'] for s in sel]):.1f}")
    print(f"   avg cost of the best DK/FD price: {100*mean([s['two'] for s in n2]):.2f}%   of the best price at all books: {100*mean([s['all'] for s in sel]):.2f}%")
    for thr in (0.0, 0.01, 0.02):
        print(f"   EV >= {100*thr:.0f}%: DK/FD {cnt('two', thr)}  | all NC books {cnt('all', thr)}")
    top = sorted(sel, key=lambda s: -s["all"])[:6]
    names = {r["event_id"]: f"{r['away']} @ {r['home']}" for r in rows}
    for s in top:
        e, m, nm, pt = s["k"]
        print(f"      {names[e]} | {m} {nm} {pt if pt is not None else ''} | fair {s['p']:.3f} | best {s['best_book']} EV {100*s['all']:+.2f}% (DK/FD {'n/a' if s['two'] is None else format(100*s['two'], '+.2f')+'%'})")
json.dump({sp: [{**s, "k": list(s["k"])} for s in v] for sp, v in res.items()}, open(sys.argv[2], "w"))
