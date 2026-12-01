"""Advice review: is each kind of pick delivering the edge it claimed?

``report.py`` judges handicapping skill and keeps promo and entertainment bets out of that record.
This module judges the *advice* instead, promos included: every pick logged to a ledger (the
practice ledger holds every daily pick, placed or not) is put in a **lane**, the kind of pick it
is, and each lane is measured three ways:

* **results against the claim** - profit next to the profit the stated probabilities promised,
  in standard deviations (``z``); wins next to the wins those probabilities imply (``z_wins``);
* **the closing price** - what the pick was worth at the price paid once the sharp market had
  finished moving (``ev_close``), and how the price before any boost compares with it
  (``clv_before``).  It converges many times faster than results;
* **a gate** - fixed rules, written before the results come in, that say whether a lane is still
  collecting evidence, proven, under watch or stopped.  The daily routine obeys them, so a lane
  that stops earning its keep stops being recommended.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, List, Optional

from .report import ENTERTAINMENT, PROMO, SETTLED

LANE_TAG = "lane:"                  # an explicit lane in a bet's tags, e.g. "lane:alt-lines" for a paper test
FUN_LANES = ("fun", "fun-parlay")   # no edge by design: measured, never gated

# The gate's rules, fixed in advance so that a good or bad week cannot move them.
MIN_CLOSES = 30                     # closing prices before the market's verdict on a lane counts
MIN_PICKS = 40                      # graded picks before results can overrule a lane's claims
MIN_RESULTS_ONLY = 100              # ... and before results alone can prove a lane that has no closing prices
EDGE_BAR = 0.02                     # the edge at the close a lane must show to count as working

IMPUTED_TAG = "p-imputed"           # a backfilled pick whose fair probability was reconstructed, not recorded
LABELS = {"single-boost": "Boosted single bets", "parlay-boost": "Boosted parlays (different games)",
          "sgp-boost": "Boosted same-game parlays", "value": "Main-line value bets", "fun": "Fun picks",
          "fun-parlay": "Fun parlays",
          # no-boost ideas on paper (tag ``lane:<name>``): judged by the same gates before any real stake
          "slow-line": "Slow regular lines (paper test)", "early-line": "Early lines (paper test)"}
STATUS_LABELS = {"collecting": "Too early to judge", "proven": "Working", "watch": "Under watch",
                 "stopped": "Stopped", "entertainment": "For fun"}


def lane_of(b: dict) -> str:
    """The kind of pick: a ``lane:`` tag if there is one, else from the tier and the market."""
    for t in b.get("tags") or []:
        if str(t).startswith(LANE_TAG):
            return str(t)[len(LANE_TAG):]
    multi = {"parlay": "parlay", "sgp": "sgp"}.get(b.get("market"))
    if b.get("tier") == ENTERTAINMENT:
        return "fun-parlay" if multi else "fun"
    if b.get("tier") == PROMO or b.get("price_before_decimal"):
        return f"{multi}-boost" if multi else "single-boost"
    return "value"


def _close_prob(b: dict) -> Optional[float]:
    """The sharp closing probability of the bet's own number (a close at another line prices another bet)."""
    close, line = b.get("close_line"), b.get("line")
    if b.get("close_fair_prob") is None or not (close is None or line is None or float(close) == float(line)):
        return None
    return float(b["close_fair_prob"])


def pick_metrics(b: dict) -> dict:
    """One pick: the claim at placement (``p``, ``ev_claimed``, dollars ``expected`` and their ``sd``)
    and the price check at the close (``ev_close`` at the price paid, ``clv_before`` at the price
    before any boost)."""
    d = float(b["price_decimal"])
    d0 = float(b.get("price_before_decimal") or d)
    stake = float(b["stake"])
    p = b.get("model_prob") if b.get("model_prob") is not None else b.get("market_prob")
    push = float(b.get("model_push_prob") or 0.0)
    out = {"bet_id": b.get("bet_id"), "lane": lane_of(b), "day": (b.get("event_date") or b.get("placed_at") or "")[:10],
           "stake": stake, "decimal": d, "status": b.get("status"), "pnl": b.get("pnl"), "p": p,
           "ev_claimed": None, "expected": None, "sd": None, "ev_close": None, "clv_before": None}
    if p is not None:
        p = float(p)
        lose = max(0.0, 1.0 - p - push)
        ev = p * (d - 1.0) - lose
        out.update(ev_claimed=ev, expected=stake * ev,
                   sd=stake * math.sqrt(max(0.0, p * (d - 1.0) ** 2 + lose - ev * ev)))
    pc = _close_prob(b)
    if pc is not None:
        out["ev_close"] = pc * (d - 1.0) - max(0.0, 1.0 - pc - push)
        out["clv_before"] = pc * d0 - 1.0
    return out


def _mean_t(values) -> tuple:
    """(mean, t-stat) of the values; no t-stat from fewer than two."""
    n = len(values)
    if not n:
        return None, None
    m = sum(values) / n
    if n < 2:
        return m, None
    se = math.sqrt(sum((v - m) ** 2 for v in values) / (n - 1) / n)
    return m, (m / se if se > 0 else None)


def _r(x, nd: int):
    return None if x is None else round(x, nd)


def summarise(rows) -> dict:
    """A group of graded picks (``pick_metrics`` rows): the record and the money, the results against
    the claim (``z``: profit vs the profit the stated probabilities promised; ``z_wins``: wins vs the
    wins they imply; ``z_zero``: profit vs no edge at all at the prices paid), and the closing prices."""
    rows = list(rows)
    priced = [r for r in rows if r["p"] is not None]
    expected = sum(r["expected"] for r in priced)
    sd = math.sqrt(sum(r["sd"] ** 2 for r in priced))
    decided = [r for r in priced if r["status"] in ("win", "loss")]
    sd_wins = math.sqrt(sum(r["p"] * (1 - r["p"]) for r in decided))
    sd_zero = math.sqrt(sum(r["stake"] ** 2 * (r["decimal"] - 1.0) for r in rows))
    pnl = sum(r["pnl"] for r in rows)
    closed = [r for r in rows if r["ev_close"] is not None]
    ev_close, ev_close_t = _mean_t([r["ev_close"] for r in closed])
    clv, clv_t = _mean_t([r["clv_before"] for r in closed])
    return {
        "picks": len(rows),
        "wins": sum(r["status"] in ("win", "half_win") for r in rows),
        "losses": sum(r["status"] in ("loss", "half_loss") for r in rows),
        "pushes": sum(r["status"] == "push" for r in rows),
        "staked": round(sum(r["stake"] for r in rows), 2), "pnl": round(pnl, 2),
        "with_prob": len(priced), "expected": round(expected, 2), "sd": round(sd, 2),
        "z": _r((sum(r["pnl"] for r in priced) - expected) / sd, 3) if sd > 0 else None,
        "wins_expected": round(sum(r["p"] for r in decided), 2),
        "z_wins": _r((sum(r["status"] == "win" for r in decided) - sum(r["p"] for r in decided)) / sd_wins, 3)
        if sd_wins > 0 else None,
        "z_zero": _r(pnl / sd_zero, 3) if sd_zero > 0 else None,
        "closes": len(closed), "ev_close_mean": _r(ev_close, 4), "ev_close_t": _r(ev_close_t, 3),
        "expected_at_close": round(sum(r["stake"] * r["ev_close"] for r in closed), 2),
        "clv_before_mean": _r(clv, 4), "clv_before_t": _r(clv_t, 3),
    }


def gate(lane: str, s: dict) -> dict:
    """What a lane has earned, by fixed rules: ``collecting`` evidence, ``proven``, under ``watch``
    or ``stopped`` (fun lanes are ``entertainment``: no edge is claimed, so none is tested)."""
    if lane in FUN_LANES:
        return {"status": "entertainment", "why": "no edge by design; measured, not tested"}
    closes, mean, t = s.get("closes") or 0, s.get("ev_close_mean"), s.get("ev_close_t")
    picks, z, z_wins = s.get("with_prob") or 0, s.get("z"), s.get("z_wins")
    if closes >= MIN_CLOSES and t is not None and t <= -1.0:
        return {"status": "stopped", "why": f"at the closing prices these picks averaged {mean:+.1%} over {closes} "
                                            "picks: the edge is not there"}
    if picks >= MIN_PICKS and z_wins is not None and z_wins <= -2.5:
        return {"status": "stopped", "why": f"wins are far below the chances claimed (z = {z_wins:.2f} over {picks} picks)"}
    if closes >= MIN_CLOSES and mean is not None:
        if mean < EDGE_BAR:
            return {"status": "watch", "why": f"only {mean:+.1%} at the closing prices over {closes} picks, under the "
                                              f"{EDGE_BAR:.0%} bar"}
        if t is not None and t >= 2.0:
            return {"status": "proven", "why": f"{mean:+.1%} at the closing prices over {closes} picks (t = {t:.1f})"}
        return {"status": "collecting", "why": f"{mean:+.1%} at the closing prices over {closes} picks, not yet "
                                               "beyond doubt"}
    if picks >= MIN_PICKS and z is not None and z <= -2.0:
        return {"status": "watch", "why": f"results are far below the claim (z = {z:.2f} over {picks} picks)"}
    if not closes:
        if picks >= MIN_RESULTS_ONLY:
            ok = (z is None or z > -1.0) and (z_wins is None or z_wins > -1.0)
            return {"status": "proven" if ok else "watch",
                    "why": f"no closing prices for this kind of pick; results over {picks} picks "
                           + ("match the claim" if ok else "run below the claim")}
        return {"status": "collecting", "why": f"{MIN_RESULTS_ONLY - picks} more graded picks needed (no closing "
                                               "prices for this kind of pick)"}
    return {"status": "collecting", "why": f"{MIN_CLOSES - closes} more closing prices needed"}


def advice_review(bets: Iterable[dict], as_of: Optional[str] = None) -> dict:
    """Every graded pick in the ledger by lane, with each lane's gate, plus the last 7 and 30 days.

    ``as_of`` (YYYY-MM-DD) ends the windows; it defaults to the day of the latest graded pick."""
    bets = list(bets)
    graded = [b for b in bets if b.get("status") in SETTLED and b.get("pnl") is not None]
    rows = sorted((pick_metrics(b) for b in graded), key=lambda r: r["day"])
    as_of = as_of or (rows[-1]["day"] if rows else None)

    def last(days: int) -> dict:
        start = (date.fromisoformat(as_of) - timedelta(days=days - 1)).isoformat() if as_of else ""
        return summarise(r for r in rows if start <= r["day"] <= (as_of or ""))

    lanes = {}
    for lane in sorted({r["lane"] for r in rows}):
        s = summarise(r for r in rows if r["lane"] == lane)
        lanes[lane] = {**s, "gate": gate(lane, s)}
    return {"as_of": as_of, "since": rows[0]["day"] if rows else None, "overall": summarise(rows),
            "last_7_days": last(7), "last_30_days": last(30), "lanes": lanes,
            "open": sum(b.get("status") == "open" for b in bets),
            "imputed": sum(IMPUTED_TAG in (b.get("tags") or []) for b in graded),
            "rules": {"min_closes": MIN_CLOSES, "min_picks": MIN_PICKS, "min_results_only": MIN_RESULTS_ONLY,
                      "edge_bar": EDGE_BAR}}


def _pct(x) -> Optional[float]:
    return None if x is None else round(100 * x, 1)


def _money(s: dict) -> dict:
    return {"picks": s["picks"], "wins": s["wins"], "losses": s["losses"], "pushes": s["pushes"], "staked": s["staked"],
            "pnl": s["pnl"], "expected": s["expected"], "sd": s["sd"], "z": s["z"], "closes": s["closes"],
            "evClosePct": _pct(s["ev_close_mean"]), "clvBeforePct": _pct(s["clv_before_mean"])}


def page_card(rep: dict, bets: Iterable[dict], real_bets: Optional[Iterable[dict]] = None,
              updated_at: Optional[str] = None, risk: Optional[dict] = None) -> dict:
    """The review as the Today's Bet page shows it: totals, lanes in plain words (most money first), the
    day-by-day running profit next to the profit the claims promised, the real bets' record, and
    ``risk`` (``report.risk_summary`` of the real ledger: the limits in dollars and any stop-loss)."""
    graded = [b for b in bets if b.get("status") in SETTLED and b.get("pnl") is not None]
    series: List[dict] = []
    pnl = expected = var = 0.0
    for r in sorted((pick_metrics(b) for b in graded), key=lambda r: r["day"]):
        pnl += r["pnl"]
        expected += r["expected"] or 0.0
        var += (r["sd"] or 0.0) ** 2
        point = {"d": r["day"], "pnl": round(pnl, 2), "expected": round(expected, 2), "sd": round(math.sqrt(var), 2)}
        if series and series[-1]["d"] == r["day"]:
            series[-1] = point
        else:
            series.append(point)
    lanes = [{"lane": k, "label": LABELS.get(k, k), "status": v["gate"]["status"],
              "statusLabel": STATUS_LABELS[v["gate"]["status"]], "why": v["gate"]["why"], **_money(v)}
             for k, v in sorted(rep["lanes"].items(), key=lambda kv: -kv[1]["staked"])]
    card = {"updatedAt": updated_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "since": rep["since"], "asOf": rep["as_of"], "overall": _money(rep["overall"]),
            "last7": _money(rep["last_7_days"]), "last30": _money(rep["last_30_days"]), "lanes": lanes,
            "series": series, "open": rep["open"], "imputed": rep["imputed"]}
    if real_bets is not None:
        real = [b for b in real_bets if b.get("status") in SETTLED and b.get("pnl") is not None]
        card["real"] = {"bets": len(real), "wins": sum(b["status"] in ("win", "half_win") for b in real),
                        "losses": sum(b["status"] in ("loss", "half_loss") for b in real),
                        "pushes": sum(b["status"] == "push" for b in real),
                        "staked": round(sum(b["stake"] for b in real), 2), "pnl": round(sum(b["pnl"] for b in real), 2)}
    if risk is not None:
        card["risk"] = risk
    return card


def render_markdown(rep: dict) -> str:
    def line(name: str, s: dict) -> str:
        close = f"{s['ev_close_mean']:+.1%} over {s['closes']}" if s["closes"] else "-"
        return (f"| {name} | {s['wins']}-{s['losses']}-{s['pushes']} | {s['staked']:.2f} | {s['pnl']:+.2f} | "
                f"{s['expected']:+.2f} | {'-' if s['z'] is None else format(s['z'], '+.2f')} | {close} |")

    head = ["| | W-L-P | staked | profit | claimed | z | at the closing prices |", "|---|---|---|---|---|---|---|"]
    L = [f"# Advice review ({rep['since']} to {rep['as_of']})", "", *head, line("All picks", rep["overall"]),
         line("Last 30 days", rep["last_30_days"]), line("Last 7 days", rep["last_7_days"]), "", "## By kind of pick", "",
         "| kind | status | why | W-L-P | profit | claimed | at the closing prices |", "|---|---|---|---|---|---|---|"]
    for k, s in sorted(rep["lanes"].items(), key=lambda kv: -kv[1]["staked"]):
        close = f"{s['ev_close_mean']:+.1%} over {s['closes']}" if s["closes"] else "-"
        L.append(f"| {LABELS.get(k, k)} | {STATUS_LABELS[s['gate']['status']]} | {s['gate']['why']} | "
                 f"{s['wins']}-{s['losses']}-{s['pushes']} | {s['pnl']:+.2f} | {s['expected']:+.2f} | {close} |")
    if rep["imputed"]:
        L += ["", f"_{rep['imputed']} backfilled picks have a reconstructed fair probability, so 'claimed' is approximate._"]
    return "\n".join(L)
