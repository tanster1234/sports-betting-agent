"""Promos: profit-boost tokens, odds boosts, no-sweat bets and bonus bets, priced against fair.

DraftKings and FanDuel main lines usually cost 1-5% against a sharp fair price (the vig), so a
scan of them rarely finds value.  A promo changes the payout instead of the price, and a 25-50%
profit boost on a bet priced near fair more than pays the vig.  Every number here starts from a
fair ``p_win`` (a sharp no-vig or exchange price), never from the book's own price.

Kinds of promo
--------------
* ``profit``  : a profit boost b (0.5 = 50%) multiplies the winnings only, so the boosted decimal
  is D = 1 + (d - 1)(1 + b) and EV = ev(p, D, p_push) = EV0 + b * p * (d - 1).  A fair bet gains
  b * (1 - p): longer prices gain more, but only while they stay near fair.  DK/FD tokens need
  total odds of -200 or longer, and cashing out forfeits the boost.
* ``odds``    : the book posts the boosted price itself ("+100, was -125").  The candidate's price
  is the boosted one; ``price_before`` (optional) is the original.
* ``nosweat`` : a losing stake comes back as a bonus bet worth ``conversion`` (about 0.65) of cash,
  so EV = EV0 + p_loss * conversion.  It is not risk-free: the refund is a bonus bet, not cash.
* ``bonus``   : a bonus bet's stake is not returned, so $1 of bonus is worth p * (d - 1) in cash.

Parlays: a candidate with ``legs`` [{p_win, price}] is priced as independent legs, p = prod(p_i)
and d = prod(d_i), and a profit boost multiplies the whole parlay profit.  Same-game legs are
correlated, so the product is the wrong probability and the wrong price (DK/FD price an SGP well
under the product of its legs): such a candidate needs the joint ``p_win`` (``betlab parlay
--corr`` or ``betlab slips``) and the book's own SGP ``price``, or it is refused.

"Skip if worse than" prices round toward the better price, so the number shown clears the bar.

Stakes come from the same fractional Kelly and caps as any other bet, on the boosted payout, and
then the token's max wager.  A promo justifies at most one normal-sized bet whose promo EV clears
the bar, never a bigger stake or a bet beyond the caps: when nothing clears it, let the token expire.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple, Union

from .kelly import kelly_fraction, stake_plan
from .odds import (
    OddsError,
    decimal_to_american,
    ev,
    format_american,
    format_american_at_least,
    min_price_for_ev,
    parlay_decimal,
    parse_price,
)
from .profile import DEFAULTS, min_ev_for, stake_limits
from .report import exposure_keys

KINDS = ("profit", "odds", "nosweat", "bonus")
MIN_PRICE = -200        # DK/FD profit-boost tokens: total odds of -200 or longer
CONVERSION = 0.65       # cash value of $1 of bonus bet, used unhedged at about +150 to +400
BONUS_MIN_P = 0.25      # bonus bets: on a small bankroll, skip longshots that rarely win
MULTI_LEG = ("parlay", "sgp")

Price = Union[str, int, float]


# ---------------------------------------------------------------------------
# The math of one promo
# ---------------------------------------------------------------------------

def parse_boost(text: Union[str, float]) -> float:
    """'50%', '50' or 0.5 -> 0.5.  A bare number up to 1 is a fraction and one above 5 a percent;
    a bare 2 could mean 2% or 200%, so a bare number above 1 and up to 5 is refused."""
    s = str(text).strip()
    try:
        x = float(s.rstrip("%").strip())
    except ValueError as exc:
        raise OddsError(f"cannot parse boost {text!r}; use 50% or 0.5") from exc
    if s.endswith("%") or x > 5:
        b = x / 100.0
    elif x <= 1:
        b = x
    else:
        raise OddsError(f"ambiguous boost {text!r}: write {x:g}% or {100 * x:g}%")
    if b < 0:
        raise OddsError(f"a boost cannot be negative, got {text!r}")
    return b


def profit_boosted_decimal(decimal: float, boost: float) -> float:
    """Decimal odds after a profit boost: only the profit is multiplied.  -110 with 50% -> +136."""
    d, b = float(decimal), float(boost)
    if d <= 1:
        raise OddsError(f"decimal odds must be > 1, got {decimal}")
    if b < 0:
        raise OddsError(f"a boost cannot be negative, got {boost}")
    return 1.0 + (d - 1.0) * (1.0 + b)


def boost_ev(p_win: float, decimal: float, boost: float, p_push: float = 0.0) -> float:
    """EV per $1 of a profit-boosted bet; a push returns the stake."""
    return ev(p_win, profit_boosted_decimal(decimal, boost), p_push)


def breakeven_boost(p_win: float, decimal: float, p_push: float = 0.0) -> float:
    """Smallest profit boost that makes the bet break even (0 when it already is +EV).

    EV rises linearly with the boost, EV(b) = EV0 + b * p * (d - 1), so b = -EV0 / (p * (d - 1)).
    -110 at a fair 50%: 10%; at 48%: 19.2%.
    """
    e0 = ev(p_win, decimal, p_push)
    if e0 >= 0:
        return 0.0
    p = float(p_win)
    if p <= 0:
        raise OddsError("no boost helps a bet that cannot win")
    return -e0 / (p * (float(decimal) - 1.0))


def min_base_decimal(p_win: float, boost: float, min_ev: float = 0.0, p_push: float = 0.0) -> float:
    """Worst ORIGINAL decimal price that still clears ``min_ev`` once the profit boost is applied.

    The boosted price must reach (1 + min_ev - p_push) / p (``min_price_for_ev``); undoing the boost
    on the profit gives d = 1 + (D - 1) / (1 + b).  This is the token's "skip if worse than" number.
    """
    if float(boost) < 0:
        raise OddsError(f"a boost cannot be negative, got {boost}")
    need = min_price_for_ev(p_win, min_ev, p_push)
    return 1.0 + (need - 1.0) / (1.0 + float(boost))


def min_base_american(p_win: float, boost: float, min_ev: float = 0.0, p_push: float = 0.0) -> Optional[str]:
    """``min_base_decimal`` as American odds, rounded toward the better price; None when every price
    clears the bar."""
    return _american_at_least(min_base_decimal(p_win, boost, min_ev, p_push))


def implied_profit_boost(decimal_before: float, decimal_after: float) -> float:
    """The profit boost an odds boost amounts to: -125 -> +100 is a 25% profit boost."""
    before, after = float(decimal_before), float(decimal_after)
    if before <= 1 or after <= 1:
        raise OddsError("decimal odds must be > 1")
    return (after - 1.0) / (before - 1.0) - 1.0


def bonus_bet_value(p_win: float, decimal: float, p_push: float = 0.0) -> float:
    """Cash value of $1 of bonus bet: the stake is not returned, so it is p * (d - 1).

    A push: if the book hands the bonus bet back and you use it again on a similar bet, the value
    is p * (d - 1) / (1 - p_push); keep ``p_push`` at 0 when a push forfeits it or cannot happen.
    The value is 1 + EV0 - p, so it grows with the price: longshots score best but rarely win.
    """
    p, d, pp = float(p_win), float(decimal), float(p_push)
    if d <= 1:
        raise OddsError(f"decimal odds must be > 1, got {decimal}")
    if not (0 <= p <= 1 and 0 <= pp < 1 and p + pp <= 1 + 1e-12):
        raise OddsError(f"invalid probabilities win={p_win} push={p_push}")
    return p * (d - 1.0) / (1.0 - pp)


def no_sweat_ev(p_win: float, decimal: float, conversion: float = CONVERSION, p_push: float = 0.0) -> float:
    """EV per $1 of a no-sweat bet: a losing stake comes back as a bonus bet worth ``conversion``.

    EV = EV0 + p_loss * conversion; a push returns the cash stake.  Assumes the stake is within the
    refund cap.  -110 at a fair 50% with conversion 0.65: +28%.
    """
    c = float(conversion)
    if not 0 <= c < 1:
        raise OddsError(f"conversion must be in [0, 1), got {conversion}")
    p_loss = max(0.0, 1.0 - float(p_win) - float(p_push))
    return ev(p_win, decimal, p_push) + p_loss * c


# ---------------------------------------------------------------------------
# Candidates
# ---------------------------------------------------------------------------

def from_scan_rows(rows: Sequence[dict], sport: Optional[str] = None, book: str = "DraftKings") -> List[dict]:
    """Candidates from a book-vs-exchange scan's rows ({pick, dk, p, push, market, game, start, ...})."""
    out = []
    for r in rows:
        c = {"label": r.get("pick", r.get("label")), "price": r.get("dk", r.get("price")),
             "p_win": r.get("p", r.get("p_win")), "p_push": float(r.get("push", r.get("p_push")) or 0.0),
             "market": r.get("market", "spread"), "book": r.get("book", book)}
        for k in ("game", "start", "sport", "kalshi_vol", "exact_strike"):
            if r.get(k) is not None:
                c[k] = r[k]
        if sport and "sport" not in c:
            c["sport"] = sport
        out.append(c)
    return out


def _when(iso, zone=timezone.utc, end_of_day: bool = False) -> Optional[datetime]:
    """An ISO time; one without an offset is read in ``zone``, and with ``end_of_day`` a date alone
    means the end of that day (a token "expiring Oct 18" runs through Oct 18)."""
    s = str(iso or "").strip()
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if end_of_day and len(s) == 10:
        t = t.replace(hour=23, minute=59, second=59)
    return t if t.tzinfo else t.replace(tzinfo=zone)


def covered(candidates: Sequence[dict], games: Sequence[str] = (), sports: Sequence[str] = (),
            before: Optional[str] = None, tz: str = "America/New_York") -> Tuple[List[dict], Dict[str, int]]:
    """The candidates a promo covers: most tokens name their games, a sport and an expiry.

    ``games``: a candidate's game must be one of these, both teams in either order, written with
    '@', 'at', 'vs' or ' - ' (case, accents and 'St'/'State' ignored: 'Ohio State vs Indiana'
    matches 'Ohio St @ Indiana'); a single team matches its games only ('Texas' is not North
    Texas).  ``sports``: one of these sports.  ``before``: the token's expiry (ISO), so the game
    must start by then; a time without an offset is read in ``tz`` and a date alone means the end
    of that day.  Returns (kept, {reason: number dropped}).
    """
    from .kalshi import same_game  # kalshi imports this module, so import late
    from .report import _zone
    zone = _zone(tz)
    want = [g for g in games if str(g or "").strip()]
    sport_set = {str(s).lower() for s in sports}
    expiry = None
    if before:
        expiry = _when(before, zone, end_of_day=True)
        if expiry is None:
            raise ValueError(f"cannot read the expiry {before!r}; use ISO, e.g. 2026-10-18T02:00-04:00 "
                             f"(without an offset it is read in {tz}; a date alone means the end of that day)")
    kept: List[dict] = []
    dropped: Dict[str, int] = {}

    def drop(reason: str) -> None:
        dropped[reason] = dropped.get(reason, 0) + 1

    for c in candidates:
        if want and not any(same_game(w, c.get("game")) for w in want):
            drop("not one of the promo's games")
        elif sport_set and str(c.get("sport") or "").lower() not in sport_set:
            drop("not the promo's sport")
        elif expiry is not None and _when(c.get("start"), zone) is None:
            drop("no start time to check against the expiry")
        elif expiry is not None and _when(c["start"], zone) > expiry:
            drop("starts after the promo expires")
        else:
            kept.append(c)
    return kept, dropped


def _decimal(c: dict, price_key: str = "price", dec_key: str = "decimal") -> Optional[float]:
    if c.get(dec_key) is not None:
        d = float(c[dec_key])
        if d <= 1:
            raise OddsError(f"decimal odds must be > 1, got {d}")
        return d
    if c.get(price_key) is not None:
        return parse_price(c[price_key])
    return None


def _push(c: dict) -> float:
    """A bet's push probability: ``p_push``, or ``push`` as a scan row names it."""
    return float(c.get("p_push", c.get("push")) or 0.0)


def _american(d: Optional[float]) -> Optional[str]:
    return format_american(decimal_to_american(d)) if d is not None and d > 1.0 + 1e-9 else None


def _american_at_least(d: Optional[float]) -> Optional[str]:
    """A worst acceptable price, rounded toward the better price so it still clears the bar."""
    return format_american_at_least(d) if d is not None and d > 1.0 + 1e-9 else None


def _fair_american(p_win: float, p_push: float) -> Optional[str]:
    p_loss = 1.0 - p_win - p_push
    if p_win <= 0 or p_loss <= 0:
        return None
    return _american(1.0 + p_loss / p_win)


def _priced(c: dict) -> dict:
    """p_win, p_push, decimal and market of a single bet or a parlay; ValueError names the problem."""
    legs = c.get("legs") or []
    d = _decimal(c)
    market = str(c.get("market") or "spread").lower()
    if not legs:
        if d is None or c.get("p_win") is None:
            raise ValueError("needs p_win and a price (or decimal)")
        return _checked({"p_win": float(c["p_win"]), "p_push": _push(c), "decimal": d,
                         "market": market, "n_legs": 1})
    if any(_push(leg) > 0 for leg in legs):
        raise ValueError("a parlay leg can push, which changes the payout: drop it or bet it as a single")
    if len(legs) > 1 and (c.get("p_win") is None or d is None):
        from .kalshi import game_key  # kalshi imports this module, so import late
        # the product of the legs' chances and prices holds only for legs in different games
        games = [game_key(leg.get("game")) for leg in legs]
        if not all(games):
            raise ValueError("a parlay leg has no game, so legs in the same game cannot be ruled out: name "
                             "each leg's game, or supply the joint p_win and the book's price")
        if len(set(games)) < len(games):         # one game however it is written ('A @ B', 'B vs A')
            # neither the product of the legs' chances nor of their prices: the book prices an SGP itself
            raise ValueError("same-game legs are correlated: supply the joint p_win (betlab parlay --corr or "
                             "betlab slips) and the book's SGP price")
    if d is None:
        decs = [_decimal(leg) for leg in legs]
        if None in decs:
            raise ValueError("a parlay leg has no price")
        d = parlay_decimal(decs)
    if c.get("p_win") is not None:
        p = float(c["p_win"])
    elif any(leg.get("p_win") is None for leg in legs):
        raise ValueError("a parlay leg has no p_win")
    else:
        p = math.prod(float(leg["p_win"]) for leg in legs)
    if len(legs) > 1 and market not in MULTI_LEG:
        market = "parlay"
    return _checked({"p_win": p, "p_push": _push(c), "decimal": d, "market": market,
                     "n_legs": len(legs)})


def _checked(q: dict) -> dict:
    if not 0 < q["p_win"] < 1 or not 0 <= q["p_push"] < 1 or q["p_win"] + q["p_push"] > 1 + 1e-12:
        raise ValueError(f"invalid probabilities win={q['p_win']} push={q['p_push']}")
    return q


def _worst_price(kind: str, p: float, pp: float, min_ev: float, boost: Optional[float],
                 conversion: float) -> Optional[float]:
    """Worst price on the slip that still clears ``min_ev`` (the original price for a profit boost)."""
    if kind == "profit":
        return min_base_decimal(p, boost or 0.0, min_ev, pp)
    if kind == "odds":
        return min_price_for_ev(p, min_ev, pp)
    if kind == "nosweat":
        # p*(d-1) - q*(1-c) >= min_ev with q = 1 - p - p_push
        return (min_ev + p + (1.0 - p - pp) * (1.0 - conversion)) / p
    return None


def _evaluate(c: dict, q: dict, kind: str, boost: Optional[float], conversion: float, prof: dict,
              floor_d: Optional[float] = None) -> dict:
    """The promo's economics for one candidate (no stake yet); ``floor_d``: the promo's minimum odds."""
    p, pp, d = q["p_win"], q["p_push"], q["decimal"]
    base: Optional[float] = d
    if kind == "profit":
        paid = profit_boosted_decimal(d, boost or 0.0)
        promo = ev(p, paid, pp)
        breakeven = (1.0 - pp) / paid
    elif kind == "odds":
        if _decimal(c) is None:
            raise ValueError("an odds boost needs the boosted price")
        paid, base = d, _decimal(c, "price_before", "decimal_before")
        legs = [_decimal(leg) for leg in c.get("legs") or []]
        if base is None and len(legs) > 1 and None not in legs:
            base = parlay_decimal(legs)                                 # the legs at their own prices
        promo = ev(p, paid, pp)
        breakeven = (1.0 - pp) / paid
    elif kind == "nosweat":
        paid = d
        promo = no_sweat_ev(p, d, conversion, pp)
        breakeven = (1.0 - pp) * (1.0 - conversion) / (d - conversion)
    else:
        paid = d
        promo = bonus_bet_value(p, d, pp)
        breakeven = None
    bar = 0.0 if kind == "bonus" else min_ev_for(prof, q["market"])
    row = {k: v for k, v in c.items() if k not in ("decimal", "kelly_multiplier")}
    row.update({"market": q["market"], "p_win": round(p, 4), "p_push": round(pp, 4),
                "p_lose": round(max(0.0, 1.0 - p - pp), 4), "fair_american": _fair_american(p, pp),
                "price_american": _american(base), "decimal": round(base, 4) if base else None})
    if q["n_legs"] > 1:
        row["n_legs"] = q["n_legs"]
    if kind in ("profit", "odds"):
        row.update({"boosted_american": _american(paid), "boosted_decimal": round(paid, 4)})
    row["ev_pct"] = round(100 * ev(p, base, pp), 2) if base else None
    row["boosted_ev_pct"] = round(100 * promo, 2)
    row["breakeven_p"] = None if breakeven is None else round(breakeven, 4)
    if kind == "profit":
        row["breakeven_boost_pct"] = round(100 * breakeven_boost(p, d, pp), 2)
    if kind == "odds" and base:
        row["implied_boost_pct"] = round(100 * implied_profit_boost(base, paid), 1)
    row["min_ev_pct"] = round(100 * bar, 2)
    row["value"] = promo > 0 if kind == "bonus" else promo >= bar
    worst = _worst_price(kind, p, pp, bar, boost, conversion)
    if worst is not None and floor_d is not None:
        worst = max(worst, floor_d)              # a shorter price than the promo's minimum cannot take it
    if worst is not None:
        row["skip_if_boosted_worse_than" if kind == "odds" else "skip_if_base_worse_than"] = _american_at_least(worst)
    row.update({"_p": p, "_pp": pp, "_promo": promo, "_paid": paid, "_placed": d, "_n": q["n_legs"],
                "_mult": c.get("kelly_multiplier")})
    return row


def _size(row: dict, kind: str, conversion: float, prof: dict, bank: float, max_wager: Optional[float],
          exposed: Optional[Dict[str, float]]) -> dict:
    """Stake for a value row: fractional Kelly on the promo payout, the profile caps, then the max wager."""
    from .kalshi import game_key  # kalshi imports this module, so import late
    limits = stake_limits(prof)
    step = limits.round_to if limits.round_to > 0 else 0.01
    p, pp = row["_p"], row["_pp"]
    if kind == "bonus":
        # A bonus bet is not bankroll money: its amount is the stake, no Kelly.
        stake, caps, full = float(max_wager) if max_wager else 1.0, [], None
    else:
        mult = row["_mult"]
        if mult is None:
            mult = prof["prop_kelly_multiplier"] if row["market"] == "prop" else limits.kelly_multiplier
        dec, scale = row["_paid"], 1.0
        if kind == "nosweat":
            # Losing costs only (1 - c) of the stake, which is the same bet as staking (1 - c)x at
            # 1 + (d - 1)/(1 - c).  Scaling the multiplier by 1/(1 - c) makes the caps apply to the cash staked.
            scale = 1.0 - conversion
            dec = 1.0 + (row["_paid"] - 1.0) / scale
        cand = {"label": row.get("label"), "p_win": p, "p_push": pp, "decimal": dec,
                "kelly_multiplier": float(mult) / scale}
        if game_key(row.get("game")):
            cand["game"] = game_key(row["game"])         # matches the ledger's 'San Jose St at UTEP' too
        if row.get("sport"):
            cand["sport"] = str(row["sport"]).upper()     # exposure keys use the ledger's 'NCAAF'
        plan = stake_plan([cand], limits, exposed)[0]
        stake, caps = plan.stake, list(plan.capped_by)
        full = kelly_fraction(p, dec, pp) / scale
        if max_wager is not None and stake > float(max_wager):
            stake = math.floor(float(max_wager) / step + 1e-9) * step
            caps.append("max_wager")
            if stake < limits.min_stake:
                stake = 0.0
                caps.append("below_min_stake")
    stake = round(stake, 2)
    return {"stake": stake, "stake_pct": None if kind == "bonus" else round(100 * stake / bank, 2),
            "full_kelly_pct": None if full is None else round(100 * full, 2), "capped_by": caps,
            "expected_dollars": round(stake * row["_promo"], 2),
            "win_profit": round(stake * (row["_paid"] - 1.0), 2), "_dollars": stake * row["_promo"]}


# ---------------------------------------------------------------------------
# Ranking the uses of one promo
# ---------------------------------------------------------------------------

def _describe(kind: str, r: dict) -> str:
    if kind == "profit":
        return f"{r['label']} at {r['price_american']}, boosted to {r['boosted_american']}"
    if kind == "odds":
        was = f" (was {r['price_american']})" if r.get("price_american") else ""
        return f"{r['label']} at the boosted {r['boosted_american']}{was}"
    if kind == "nosweat":
        return f"{r['label']} at {r['price_american']} as the no-sweat bet"
    return f"{r['label']} at {r['price_american']} with the bonus bet"


def _note(kind: str, n: int, best: Optional[dict], ranked: List[dict], below: List[dict]) -> str:
    if n == 0:
        return "No candidates to price."
    if best is not None:
        lose = 100 * best["p_lose"]
        if kind == "bonus":
            return (f"Best use: {_describe(kind, best)}. The ${best['stake']:.2f} bonus bet is worth about "
                    f"${best['expected_dollars']:.2f} in cash on average, but it loses {lose:.0f}% of the time.")
        tail = "; if it loses, the stake comes back as a bonus bet, not cash" if kind == "nosweat" else ""
        return (f"Best use: {_describe(kind, best)}. EV {best['boosted_ev_pct']:+.1f}%, about "
                f"${best['expected_dollars']:.2f} on average on a ${best['stake']:.2f} stake; it still loses "
                f"{lose:.0f}% of the time{tail}. Promo value, not a handicapping edge.")
    if ranked:
        top = ranked[0]
        return (f"{top['label']} clears the value bar, but your caps leave no room for a stake today "
                f"({', '.join(top['capped_by']) or 'stake below the minimum'}).")
    if below:
        top = below[0]
        e, bar = top["boosted_ev_pct"], top["min_ev_pct"]
        shown = f"{e:+.2f}" if abs(e - bar) < 0.5 else f"{e:+.1f}"     # never "+2.5% vs the 2.5% bar"
        return (f"Nothing clears the value bar with this promo: let it expire. Closest: {_describe(kind, top)} "
                f"({shown}% vs the {bar:g}% bar).")
    return f"None of the {n} candidates can take this promo (see ineligible)."


def rank_for_token(candidates: Sequence[dict], boost: Optional[float], profile: Optional[dict],
                   bankroll: Optional[float] = None, kind: str = "profit", max_wager: Optional[float] = None,
                   min_price: Optional[Price] = MIN_PRICE, conversion: float = CONVERSION,
                   exposed: Optional[Dict[str, float]] = None, min_p_win: Optional[float] = None) -> dict:
    """Rank the ways to use one promo, best expected dollars first.

    ``candidates``: [{label, p_win, price|decimal, p_push?, market, game?, sport?, legs?}] with ``p_win``
    from a sharp fair price.  For ``kind="odds"`` the price is the boosted one (``price_before``
    optional); ``boost`` is only used by ``kind="profit"`` (0.5 = 50%).
    ``max_wager``: the token's max wager, or the no-sweat refund cap; for a bonus bet, its amount
    (default $1, i.e. value per $1).  ``min_price``: the shortest price the promo accepts, checked on
    the price on the slip (the combined price for a parlay); the default -200 is the DK/FD profit
    token's rule, so pass None for other promos unless they state one.  ``min_p_win``:
    skip bets less likely than this to win (default 0.25 for bonus bets, none otherwise).
    ``exposed``: today's exposure, as for ``betlab stake``.

    Each candidate is sized on its own, since only one of them gets the token.  ``ranked`` holds the
    rows that clear the profile's value bar for their market (``parlay`` for multi-leg), by expected
    dollars, then promo EV; ties keep the input order.  ``below_bar`` holds the rest, best EV first,
    with "skip if worse than" prices; ``best`` is the top ranked row with a stake, or None.
    """
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}, got {kind!r}")
    if kind == "profit":
        if boost is None:
            raise ValueError("a profit boost needs the boost size (0.5 = 50%)")
        boost = float(boost)
        if boost < 0:
            raise ValueError(f"a boost cannot be negative, got {boost}")
    c_val = float(conversion)
    if not 0 <= c_val < 1:
        raise ValueError(f"conversion must be in [0, 1), got {conversion}")
    prof = {**DEFAULTS, **(profile or {})}
    bank = float(bankroll or prof["bankroll"])
    prof["bankroll"] = bank
    floor_d = None if min_price is None else parse_price(min_price)
    min_p = BONUS_MIN_P if (min_p_win is None and kind == "bonus") else min_p_win
    exposed = exposure_keys(exposed)          # one game or sport however it is written
    rows: List[dict] = []
    ineligible: List[dict] = []
    for i, c in enumerate(candidates):
        label = c.get("label") or f"bet{i + 1}"
        try:
            row = _evaluate({**c, "label": label}, _priced(c), kind, boost, c_val, prof, floor_d)
        except (ValueError, TypeError) as exc:          # OddsError is a ValueError
            ineligible.append({"label": label, "reason": str(exc)})
            continue
        if floor_d is not None and row["_placed"] < floor_d - 1e-9:
            what = "the combined price" if row["_n"] > 1 else "the price"
            ineligible.append({"label": label, "price_american": _american(row["_placed"]),
                               "reason": f"{what} is shorter than {_american(floor_d)}, the promo's minimum odds"})
            continue
        if min_p is not None and row["_p"] < float(min_p):
            ineligible.append({"label": label, "p_win": row["p_win"],
                               "reason": f"wins only {100 * row['_p']:.0f}% of the time, below the "
                                         f"{100 * float(min_p):.0f}% floor"})
            continue
        rows.append(row)
    ranked = [{**r, **_size(r, kind, c_val, prof, bank, max_wager, exposed)} for r in rows if r["value"]]
    ranked.sort(key=lambda r: (-r["_dollars"], -r["_promo"]))
    below = sorted((r for r in rows if not r["value"]), key=lambda r: -r["_promo"])
    best = next((r for r in ranked if r["stake"] > 0), None)
    note = _note(kind, len(candidates), best, ranked, below)

    def clean(r: Optional[dict]) -> Optional[dict]:
        return None if r is None else {k: v for k, v in r.items() if not k.startswith("_")}

    return {"kind": kind, "boost": boost if kind == "profit" else None, "bankroll": bank,
            "max_wager": max_wager, "min_price": _american(floor_d),
            "conversion": c_val if kind == "nosweat" else None,
            "best": clean(best), "ranked": [clean(r) for r in ranked], "below_bar": [clean(r) for r in below],
            "ineligible": ineligible, "note": note}
