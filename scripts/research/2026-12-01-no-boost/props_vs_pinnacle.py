"""Tonight's NBA props at the NC books against Pinnacle's power no-vig price at the same line, with a second check
against the other books' own no-vig average (a price must look good by both to count)."""
import json, sys, collections
from betlab.odds import american_to_decimal, devig_american

d = json.load(open(sys.argv[1]))
TWO = ("draftkings", "fanduel")
tot = collections.Counter(); found = []; costs = collections.defaultdict(list); holds = collections.defaultdict(list)
for eid, rows in d.items():
    rows = [r for r in rows if r.get("price") is not None and r.get("point") is not None]
    game = f"{rows[0]['away']} @ {rows[0]['home']}" if rows else eid
    pairs = collections.defaultdict(dict)                       # (book, market, player, point) -> {Over: price, Under: price}
    for r in rows:
        pairs[(r["book"], r["market"], r["description"], r["point"])][r["name"]] = r["price"]
    fair = {}                                                   # book -> (market, player, point) -> {side: p}
    for (b, m, pl, pt), v in pairs.items():
        if set(v) == {"Over", "Under"}:
            po, pu = devig_american([v["Over"], v["Under"]], "power")
            fair.setdefault(b, {})[(m, pl, pt)] = {"Over": po, "Under": pu}
            holds[b].append(1 / american_to_decimal(v["Over"]) + 1 / american_to_decimal(v["Under"]) - 1)
    pin = fair.get("pinnacle", {})
    for (b, m, pl, pt), v in pairs.items():
        if b == "pinnacle" or (m, pl, pt) not in pin:
            continue
        others = [fair[o][(m, pl, pt)] for o in fair if o not in (b, "pinnacle") and (m, pl, pt) in fair[o]]
        for side, price in v.items():
            p = pin[(m, pl, pt)][side]
            e = p * american_to_decimal(price) - 1
            tot[b] += 1; costs[b].append(e)
            p2 = sum(o[side] for o in others) / len(others) if others else None
            e2 = None if p2 is None else p2 * american_to_decimal(price) - 1
            found.append({"game": game, "book": b, "market": m, "player": pl, "point": pt, "side": side, "price": price,
                          "p_pin": round(p, 4), "ev_pin": round(e, 4), "p_others": None if p2 is None else round(p2, 4),
                          "ev_others": None if e2 is None else round(e2, 4), "n_others": len(others)})
mean = lambda xs: sum(xs) / len(xs) if xs else float("nan")
print("two-way margin by book:", {b: f"{100*mean(v):.1f}% (n={len(v)})" for b, v in holds.items()})
print("prop sides at the same line as Pinnacle:", dict(tot))
for b in tot:
    print(f"  {b}: avg cost {100*mean(costs[b]):.2f}%")
def count(books, thr, both):
    return sum(1 for f in found if f["book"] in books and f["ev_pin"] >= thr and (not both or (f["ev_others"] is not None and f["ev_others"] >= thr)))
allb = tuple(tot)
for thr in (0.0, 0.02, 0.04):
    print(f"EV >= {100*thr:.0f}% vs Pinnacle: DK/FD {count(TWO, thr, False)} | all four {count(allb, thr, False)}   ...and also vs the other books: DK/FD {count(TWO, thr, True)} | all four {count(allb, thr, True)}")
print("n sides DK/FD:", sum(tot[b] for b in TWO), " all four:", sum(tot.values()))
top = sorted(found, key=lambda f: -f["ev_pin"])[:14]
for f in top:
    print(f"  {f['book']:10s} {f['player']} {f['market'].replace('player_','')} {f['side']} {f['point']} at {f['price']:+d} | Pinnacle fair {f['p_pin']:.3f} EV {100*f['ev_pin']:+.1f}% | others' fair {f['p_others']} EV {'' if f['ev_others'] is None else format(100*f['ev_others'], '+.1f')+'%'} ({f['game']})")
json.dump(found, open(sys.argv[2], "w"))
