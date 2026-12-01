import json
from datetime import date, datetime, timedelta, timezone

import pytest

from betlab.ledger import Ledger, LedgerError, infer_side, pnl_for
from betlab.odds import OddsError
from betlab.profile import DEFAULTS
from betlab.report import (
    bets_needed,
    bootstrap_roi_ci,
    brier_scores,
    calibration,
    drawdown,
    performance_report,
    render_markdown,
    risk_summary,
    stop_loss_hit,
    t_test,
    tilt_check,
    todays_exposure,
)


@pytest.fixture
def ledger(tmp_path):
    return Ledger(str(tmp_path / "bets.jsonl"))


def _place(L, **kw):
    base = dict(sport="WNBA", event="NY @ ATL", market="spread", selection="ATL -3.5", line=-3.5, price=-110, stake=20)
    base.update(kw)
    return L.place(**base)


@pytest.mark.parametrize("result,expected", [("win", 20 * 0.909091), ("loss", -20), ("push", 0), ("void", 0),
                                             ("half_win", 10 * 0.909091), ("half_loss", -10)])
def test_pnl_for(result, expected):
    assert pnl_for(result, 20, 1.909091) == pytest.approx(expected, abs=1e-4)


def test_place_settle_flow(ledger):
    b = _place(ledger, model_prob=0.55)
    assert b["price_decimal"] == pytest.approx(1.909091, abs=1e-6)
    assert b["ev_at_placement"] == pytest.approx(0.55 * 0.909091 - 0.45, abs=1e-5)
    s = ledger.settle(b["bet_id"], "win")
    assert s["pnl"] == pytest.approx(18.18)
    [state] = ledger.bets()
    assert state["status"] == "win" and state["pnl"] == pytest.approx(18.18)


def test_double_settlement_requires_correction(ledger):
    b = _place(ledger)
    ledger.settle(b["bet_id"], "loss")
    with pytest.raises(LedgerError):
        ledger.settle(b["bet_id"], "win")
    ledger.settle(b["bet_id"], "push", correction_reason="stat correction: game graded push")
    [state] = ledger.bets()
    assert state["status"] == "push" and state["pnl"] == 0 and state["corrections"]


def test_validation(ledger):
    with pytest.raises(LedgerError):
        _place(ledger, stake=0)
    with pytest.raises(LedgerError):
        _place(ledger, market="banana")
    with pytest.raises(OddsError):
        _place(ledger, price="+50")
    with pytest.raises(LedgerError):
        _place(ledger, model_prob=1.2)
    _place(ledger, bet_id="fixed1")
    with pytest.raises(LedgerError):
        _place(ledger, bet_id="fixed1")
    with pytest.raises(LedgerError):
        ledger.settle("nope", "win")


def test_hash_chain_detects_edits_and_deletions(ledger):
    a = _place(ledger)
    _place(ledger, selection="NY +3.5", line=3.5)
    ledger.settle(a["bet_id"], "win")
    assert ledger.verify()["ok"]
    lines = ledger.path.read_text().splitlines()
    # deletion
    ledger.path.write_text("\n".join([lines[0], lines[2]]) + "\n")
    assert not ledger.verify()["ok"]
    # edit
    ev = json.loads(lines[1])
    ev["stake"] = 999
    ledger.path.write_text("\n".join([lines[0], json.dumps(ev), lines[2]]) + "\n")
    assert not ledger.verify()["ok"]


def test_close_same_line_clv(ledger):
    b = _place(ledger, price=-105)
    c = ledger.close(b["bet_id"], -125, close_line=-3.5, close_other_price=105)
    assert c["clv_ev"] > 0 and c["clv_prob"] > 0
    assert c["clv_price_only"] == pytest.approx((1 + 100 / 105) / (1 + 100 / 125) - 1, abs=1e-6)


def test_close_moved_spread_and_total_are_signed(ledger):
    sp = _place(ledger, line=-4.5, selection="ATL -4.5")
    c = ledger.close(sp["bet_id"], -110, close_line=-6.5, close_other_price=-110)
    assert c["clv_points"] == 2.0 and c["clv_ev"] > 0
    ov = _place(ledger, market="total", selection="Over 168.5", line=168.5)
    c2 = ledger.close(ov["bet_id"], -110, close_line=166.5, close_other_price=-110)
    assert c2["clv_points"] == -2.0 and c2["clv_ev"] < 0


def test_boosted_bet_measures_clv_on_the_price_before_the_boost(ledger):
    """+136 is -110 with a 50% boost; an unchanged -110/-110 close is the usual -4.5% CLV, not +18%."""
    b = _place(ledger, price=136, price_before=-110, model_prob=0.5, market_prob=0.5, tags=["boost"])
    assert b["tier"] == "promo" and b["price_before_american"] == -110 and b["price_decimal"] == pytest.approx(2.36)
    c = ledger.close(b["bet_id"], -110, close_line=-3.5, close_other_price=-110)
    assert c["clv_basis"] == "price_before" and c["clv_ev"] == pytest.approx(0.5 * (1 + 100 / 110) - 1, abs=1e-6)
    moved = _place(ledger, price=136, price_before=-110, line=-4.5, selection="ATL -4.5")
    m = ledger.close(moved["bet_id"], -110, close_line=-6.5, close_other_price=-110)
    plain = ledger.close(_place(ledger, line=-4.5, selection="ATL -4.5")["bet_id"], -110, close_line=-6.5,
                         close_other_price=-110)
    assert m["clv_ev"] == plain["clv_ev"]                      # moved line: same CLV as the unboosted bet
    ledger.settle(b["bet_id"], "win")
    assert ledger.bets()[0]["pnl"] == 27.2                         # $20 paid at the boosted +136
    with pytest.raises(LedgerError, match="tier promo"):
        _place(ledger, price=136, price_before=-110, tier="B")
    # swapped prices would pay the unboosted -110 and book the boost as +18% CLV
    for before in (136, -110):
        with pytest.raises(LedgerError, match="price_before must be the worse"):
            _place(ledger, price=-110, price_before=before)


def test_bonus_bet_loss_costs_no_cash(ledger):
    b = _place(ledger, price=200, stake=10, bonus=True, model_prob=0.35)
    assert b["tier"] == "promo" and b["bonus"] is True and b["ev_at_placement"] == pytest.approx(0.70)
    ledger.settle(b["bet_id"], "loss")
    w = _place(ledger, price=200, stake=10, bonus=True)
    ledger.settle(w["bet_id"], "win")
    assert [x["pnl"] for x in ledger.bets()] == [0.0, 20.0]       # winnings only: the stake was never cash
    assert "bonus" not in _place(ledger)                           # ordinary bets are unchanged


def test_infer_side():
    assert infer_side("total", "Over 168.5") == "over"
    assert infer_side("prop", "A'ja Wilson under 24.5 points") == "under"
    assert infer_side("spread", "ATL -3.5") is None


def test_void(ledger):
    b = _place(ledger)
    ledger.void(b["bet_id"], "game postponed")
    [st] = ledger.bets()
    assert st["status"] == "void" and st["pnl"] == 0


# ---------------- reports ----------------
def _bets(n_win, n_loss, stake=10.0, dec=1.909091, clv=None, prob=None, day="2026-07-0"):
    rows = []
    for i in range(n_win + n_loss):
        win = i < n_win
        rows.append({"status": "win" if win else "loss", "stake": stake, "price_decimal": dec,
                     "pnl": stake * (dec - 1) if win else -stake, "sport": "WNBA", "market": "total",
                     "book": "DK", "tier": None, "clv_ev": clv, "model_prob": prob,
                     "placed_at": f"2026-07-{1 + i % 28:02d}T12:00:00", "settled_at": f"2026-07-{1 + i % 28:02d}T23:00:00",
                     "event_date": f"2026-07-{1 + i % 28:02d}"})
    return rows


def test_report_core_numbers():
    rows = _bets(60, 40)
    rep = performance_report(rows, bankroll_start=1000)
    o = rep["overall"]
    assert (o["wins"], o["losses"]) == (60, 40)
    assert o["roi_pct"] == pytest.approx(100 * (60 * 9.09091 - 400) / 1000, abs=0.01)
    lo, hi = o["roi_ci95_pct"]
    assert lo < o["roi_pct"] < hi
    assert "verdict" in rep and rep["by_market"]["total"]["bets"] == 100
    md = render_markdown(rep)
    assert "Performance review" in md and "Verdict" in md


def test_verdict_small_sample():
    assert "Too few" in performance_report(_bets(10, 5))["verdict"]


def test_verdict_uses_clv():
    rows = _bets(50, 50)
    for i, b in enumerate(rows):
        b["clv_ev"] = 0.03 + (0.01 if i % 2 else -0.01)
    assert "Positive, statistically significant CLV" in performance_report(rows)["verdict"]
    for i, b in enumerate(rows):
        b["clv_ev"] = -0.03 + (0.01 if i % 2 else -0.01)
    assert "Negative, significant CLV" in performance_report(rows)["verdict"]


def test_calibration_and_brier_skill():
    rows = _bets(55, 45, prob=0.55)
    for b in rows:
        b["close_fair_prob"] = 0.5
    cal = calibration(rows)
    assert cal and cal[0]["n"] == 100 and cal[0]["actual"] == pytest.approx(0.55)
    br = brier_scores(rows)
    assert br["brier_model"] == pytest.approx(0.2475, abs=1e-4)
    assert br["brier_market"] == pytest.approx(0.25)
    assert br["brier_skill_vs_market"] > 0


def test_market_brier_uses_the_bets_that_have_one():
    rows = _bets(55, 45, prob=0.55)
    for b in rows:
        b["close_fair_prob"] = 0.5
    full = brier_scores(rows)
    rows.append(dict(rows[0], close_fair_prob=None, market_prob=None))     # e.g. a bet logged without one
    br = brier_scores(rows)
    assert br["n"] == 101 and br["n_market"] == 100
    assert br["brier_market"] == full["brier_market"] and br["brier_skill_vs_market"] == full["brier_skill_vs_market"]
    # the model's Brier on the same bets as the market's is shown next to it
    small = brier_scores([dict(rows[0], model_prob=0.9, close_fair_prob=None, market_prob=None, status="win")] * 2
                         + [dict(rows[0], model_prob=0.5, close_fair_prob=0.5, status="loss"),
                            dict(rows[0], model_prob=0.4, close_fair_prob=0.5, status="win")])
    assert small["brier_model"] == 0.1575 and small["brier_model_on_market_bets"] == 0.305
    assert small["brier_market"] == 0.25 and small["brier_skill_vs_market"] == round(1 - 0.305 / 0.25, 4)


def test_market_brier_ignores_a_close_at_another_number():
    """-3.5 closing at -6.5: the close prices -6.5 covering, not the bet; use the probability at placement."""
    bet = dict(_bets(1, 0, prob=0.55)[0], line=-3.5, market_prob=0.52)
    assert brier_scores([dict(bet, close_line=-6.5, close_fair_prob=0.62)])["brier_market"] == round(0.48 ** 2, 4)
    assert brier_scores([dict(bet, close_line=-3.5, close_fair_prob=0.62)])["brier_market"] == round(0.38 ** 2, 4)
    assert brier_scores([dict(bet, close_fair_prob=0.62)])["brier_market"] == round(0.38 ** 2, 4)   # no close line


def test_promo_bets_stay_out_of_the_skill_record():
    """A run of 50% boosts is promo value; it must not read as picking skill."""
    rows = _bets(50, 50, clv=0.0)
    promo = _bets(40, 20, dec=2.3636, clv=-0.045)
    for b in promo:
        b["tier"] = "promo"
    bonus = dict(_bets(0, 1)[0], tier="promo", bonus=True, pnl=0.0)
    rep = performance_report(rows + promo + [bonus], bankroll_start=1000)
    assert rep["overall"] == performance_report(rows)["overall"] and rep["clv_test"]["n"] == 100
    assert "Inconclusive" in rep["verdict"] and "promo" not in rep["by_tier"]
    p = rep["promo"]
    assert p["bets"] == 61 and p["staked"] == 600.0 and p["bonus_staked"] == 10.0     # bonus stake is not cash
    assert p["pnl"] == pytest.approx(40 * 13.636 - 200, abs=0.01) and p["avg_clv_pct"] == -4.5
    assert rep["drawdown"]["current_bankroll"] == pytest.approx(1000 + rep["overall"]["pnl"] + p["pnl"], abs=0.01)
    assert "**Promo bets**" in render_markdown(rep)


def test_promo_roi_is_on_cash_bets_only():
    """Bonus-bet winnings are real money in pnl, but there was no cash stake to return them on."""
    bonus = [dict(_bets(1, 0)[0], tier="promo", bonus=True, stake=10.0, pnl=10.0) for _ in range(5)]
    push = dict(_bets(0, 1)[0], tier="promo", status="push", stake=5.0, pnl=0.0)
    p = performance_report(bonus + [push])["promo"]
    assert p["staked"] == 5.0 and p["pnl"] == 50.0 and p["roi_pct"] == 0.0           # not 1000%
    assert p["bonus_staked"] == 50.0 and p["bonus_pnl"] == 50.0
    only_bonus = performance_report(bonus)["promo"]
    assert only_bonus["roi_pct"] is None and only_bonus["bonus_pnl"] == 50.0


def test_todays_exposure_and_stop_loss():
    prof = dict(DEFAULTS, bankroll=200.0)
    today = date(2026, 10, 17)
    bets = [{"status": "open", "stake": 6.0, "sport": "NCAAF", "event": "TCU @ Baylor",
             "placed_at": "2026-10-17T15:00:00+00:00"},
            {"status": "open", "stake": 4.0, "sport": "NFL", "event": "CAR @ PHI",       # placed yesterday, open
             "placed_at": "2026-10-16T15:00:00+00:00"},
            {"status": "loss", "stake": 2.0, "pnl": -2.0, "sport": "NCAAF", "event": "ND @ BYU", "bonus": True,
             "placed_at": "2026-10-17T15:00:00+00:00", "settled_at": "2026-10-17T20:00:00+00:00"},
            {"status": "void", "stake": 9.0, "sport": "NCAAF", "event": "X @ Y", "placed_at": "2026-10-17T15:00:00+00:00"}]
    # one key per game however it is written, so the ledger's name and a scan's label meet
    assert todays_exposure(bets, 200.0, today=today) == {"__day__": 0.03, "sport:NCAAF": 0.03,
                                                         "game:baylor vs tcu": 0.03, "game:car vs phi": 0.02}
    noon = datetime(2026, 10, 17, 16, 0, tzinfo=timezone.utc)
    assert stop_loss_hit(bets, prof, now=noon) is None
    lost = bets + [{"status": "loss", "stake": 10.0, "pnl": -10.0, "placed_at": "2026-10-17T15:00:00+00:00",
                    "settled_at": "2026-10-17T23:30:00+00:00"}]                     # 7:30 PM ET: today
    assert "daily stop-loss" in stop_loss_hit(lost, prof, now=noon)
    assert stop_loss_hit(lost, prof, now=noon + timedelta(days=1)) is None
    # bankroll 200 now after losing 50: the peak was 250, a 20% fall, so pause 48 h from the settlement
    deep = [{"status": "loss", "stake": 50.0, "pnl": -50.0, "settled_at": "2026-10-01T20:00:00+00:00"}]
    msg = stop_loss_hit(deep, prof, now=datetime(2026, 10, 2, 12, tzinfo=timezone.utc))
    assert "Drawdown 20.0% >= stop-loss 20%" in msg and "pause until Oct 03 16:00" in msg      # ET
    assert stop_loss_hit(deep, prof, now=datetime(2026, 10, 3, 21, tzinfo=timezone.utc)) is None   # 48 h on
    assert stop_loss_hit(deep, prof, now=noon) is None


def test_risk_summary_puts_the_limits_in_dollars():
    """A $200 bankroll: $6 a bet (3%), $8 a game (4%), $20 a day (10%), stop for the day at -$10 (5%)."""
    prof = dict(DEFAULTS, bankroll=200.0)
    noon = datetime(2026, 10, 17, 16, 0, tzinfo=timezone.utc)
    bets = [{"status": "win", "stake": 10.0, "pnl": 9.09, "sport": "NFL", "event": "CAR @ PHI",
             "placed_at": "2026-10-16T15:00:00+00:00", "settled_at": "2026-10-16T23:00:00+00:00"},
            {"status": "open", "stake": 6.0, "sport": "NCAAF", "event": "TCU @ Baylor",
             "placed_at": "2026-10-17T15:00:00+00:00"}]
    r = risk_summary(bets, prof, now=noon)
    assert (r["bankroll"], r["maxBet"], r["maxGame"], r["maxDay"]) == (200.0, 6.0, 8.0, 20.0)
    assert (r["maxBetPct"], r["maxGamePct"], r["maxDayPct"]) == (3.0, 4.0, 10.0)
    assert r["stakedToday"] == 6.0 and r["leftToday"] == 14.0
    assert r["dailyStop"] == 10.0 and r["lostToday"] == 0.0
    assert r["drawdownPct"] == 0.0 and r["drawdownStopPct"] == 20.0 and r["peak"] == 200.0
    assert r["status"] == "ok" and r["stop"] is None


def test_risk_summary_shows_a_stop_and_the_fall_from_the_peak():
    prof = dict(DEFAULTS, bankroll=200.0)
    noon = datetime(2026, 10, 17, 16, 0, tzinfo=timezone.utc)
    bets = [{"status": "win", "stake": 10.0, "pnl": 9.09, "placed_at": "2026-10-16T15:00:00+00:00",
             "settled_at": "2026-10-16T23:00:00+00:00"},
            {"status": "loss", "stake": 6.0, "pnl": -6.0, "placed_at": "2026-10-17T13:00:00+00:00",
             "settled_at": "2026-10-17T15:00:00+00:00"},
            {"status": "loss", "stake": 5.0, "pnl": -5.0, "placed_at": "2026-10-17T13:30:00+00:00",
             "settled_at": "2026-10-17T15:30:00+00:00"}]
    r = risk_summary(bets, prof, now=noon)
    assert r["lostToday"] == 11.0 and r["status"] == "stopped" and "daily stop-loss" in r["stop"]
    assert r["leftToday"] == 0.0                                           # nothing more today
    assert r["peak"] == 211.0 and r["drawdownPct"] == pytest.approx(5.2, abs=0.05)   # 211 -> 200


def test_exposure_keys_meet_across_spellings():
    from betlab.report import exposure_keys
    out = exposure_keys({"game:San José St @ UTEP": 0.02, "sport:ncaaf": 0.02, "__day__": 0.02},
                        {"game:San Jose State at UTEP": 0.01, "sport:NCAAF": 0.01})
    assert out == {"game:san jose state vs utep": 0.03, "sport:NCAAF": 0.03, "__day__": 0.02}
    assert exposure_keys(out) == out                                      # idempotent


def test_drawdown_stop_runs_back_from_the_current_bankroll():
    """+500 then -300: the bankroll went 1000 -> 1500 -> 1200, 20% off its peak, however it is given."""
    bets = [{"status": "win", "stake": 100.0, "pnl": 500.0, "settled_at": "2026-10-05T20:00:00+00:00"},
            {"status": "loss", "stake": 300.0, "pnl": -300.0, "settled_at": "2026-10-15T20:00:00+00:00"}]
    now = datetime(2026, 10, 16, 12, tzinfo=timezone.utc)
    current = dict(DEFAULTS, bankroll=1200.0)                              # recalibrated to today's figure
    assert "Drawdown 20.0%" in stop_loss_hit(bets, current, now=now)
    assert "Drawdown 20.0%" in stop_loss_hit(bets, dict(DEFAULTS, bankroll=1000.0), bankroll=1200, now=now)
    # a profile still at the old starting figure errs toward stopping, not away from it
    assert "Drawdown 23.08%" in stop_loss_hit(bets, dict(DEFAULTS, bankroll=1000.0), now=now)
    # after the pause the peak restarts where the stop fired: a further 20% fall stops again
    more = bets + [{"status": "loss", "stake": 100.0, "pnl": -100.0, "settled_at": "2026-10-18T20:00:00+00:00"}]
    later = datetime(2026, 10, 19, 12, tzinfo=timezone.utc)
    assert stop_loss_hit(more, dict(current, bankroll=1100.0), now=later) is None      # 8.3% from 1200
    deeper = more + [{"status": "loss", "stake": 200.0, "pnl": -200.0, "settled_at": "2026-10-18T22:00:00+00:00"}]
    assert "Drawdown 25.0%" in stop_loss_hit(deeper, dict(current, bankroll=900.0), now=later)


def test_daily_stop_counts_losses_on_the_day_of_the_game():
    prof = dict(DEFAULTS, bankroll=1200.0)
    oct17 = datetime(2026, 10, 17, 16, tzinfo=timezone.utc)
    # last night's game, settled this morning: yesterday's loss, not today's
    last_night = [{"status": "loss", "stake": 60.0, "pnl": -60.0, "event_date": "2026-10-16",
                   "placed_at": "2026-10-16T20:00:00+00:00", "settled_at": "2026-10-17T13:00:00+00:00"}]
    assert stop_loss_hit(last_night, prof, now=oct17) is None
    # today's game, settled tomorrow morning: Oct 17's loss, so it does not stop Oct 18
    tonight = [dict(last_night[0], event_date="2026-10-17", settled_at="2026-10-18T13:00:00+00:00")]
    assert "daily stop-loss" in stop_loss_hit(tonight, prof, now=oct17 + timedelta(hours=7))    # 7 PM ET Oct 17
    assert stop_loss_hit(tonight, prof, now=oct17 + timedelta(days=1)) is None
    # no game date: the day it was placed
    placed = [{k: v for k, v in tonight[0].items() if k != "event_date"}]
    assert stop_loss_hit(placed, prof, now=datetime(2026, 10, 16, 22, tzinfo=timezone.utc)) is not None


def test_drawdown_and_streak():
    rows = _bets(0, 5) + _bets(3, 0)
    for i, b in enumerate(rows):
        b["settled_at"] = f"2026-08-{i + 1:02d}"
    dd = drawdown(rows, bankroll_start=100)
    assert dd["max_drawdown"] == pytest.approx(50.0)
    assert dd["longest_losing_streak"] == 5
    assert dd["max_drawdown_pct"] == pytest.approx(50.0)


def test_tilt_detector_flags_chasing():
    rows = []
    for d in range(1, 21):
        lost_prev = d % 2 == 0
        rows.append({"status": "loss" if d % 2 else "win", "stake": 50.0 if lost_prev else 10.0, "pnl": -10.0 if d % 2 else 9.0,
                     "price_decimal": 1.9, "placed_at": f"2026-06-{d:02d}T10:00:00"})
    t = tilt_check(rows)
    assert t["flag"] is True and t["ratio"] > 2


def test_bets_needed():
    assert bets_needed(0.03) == pytest.approx((1.96 * 0.95 / 0.03) ** 2, rel=0.01)
    assert bets_needed(-0.01) > 10 ** 8


def test_t_test_and_bootstrap():
    t = t_test([0.1, -0.1, 0.2, 0.0])
    assert t["n"] == 4 and t["mean"] == pytest.approx(0.05)
    lo, hi = bootstrap_roi_ci([{"stake": 1, "pnl": x} for x in (1, -1, 1, -1, 1)])
    assert lo <= 0.2 <= hi
