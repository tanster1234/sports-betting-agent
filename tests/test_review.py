import json
from pathlib import Path

import pytest

from betlab import review as R
from betlab.cli import main
from betlab.ledger import Ledger

EXAMPLE = str(Path(__file__).resolve().parent.parent / "config" / "profile.example.json")


@pytest.fixture
def ledger(tmp_path):
    return Ledger(str(tmp_path / "practice.jsonl"))


def _single(L, result="win", **kw):
    """-110 boosted 50% to +136.36, fair 50%, $6; closed at a fair 55%."""
    base = dict(sport="NBA", event="Wizards @ Mavericks", market="spread", selection="Mavericks -7.5", line=-7.5,
                price=2.363636, price_before=-110, stake=6, model_prob=0.5, event_date="2026-11-08",
                tags=["practice", "boost"])
    base.update(kw)
    b = L.place(**base)
    L.close(b["bet_id"], 1.818182, close_other_price=2.222222)
    L.settle(b["bet_id"], result)
    return b["bet_id"]


def _parlay(L, result="loss", **kw):
    """+220 boosted 30% to +286, fair 30.1% (market_prob only), $3; no closing price."""
    base = dict(sport="NBA", event="2-leg", market="parlay", selection="Pistons ML + Nuggets ML", price=3.86,
                price_before=3.2, stake=3, market_prob=0.301, event_date="2026-11-18", tags=["practice", "boost"])
    base.update(kw)
    b = L.place(**base)
    L.settle(b["bet_id"], result)
    return b["bet_id"]


# ---------------------------------------------------------------------------
# Which kind of pick is it?
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bet,lane", [
    ({"tier": "promo", "market": "spread", "price_before_decimal": 1.91}, "single-boost"),
    ({"tier": "promo", "market": "prop"}, "single-boost"),
    ({"tier": "promo", "market": "parlay"}, "parlay-boost"),
    ({"tier": "promo", "market": "sgp"}, "sgp-boost"),
    ({"tier": "entertainment", "market": "moneyline"}, "fun"),
    ({"tier": "entertainment", "market": "parlay"}, "fun-parlay"),
    ({"tier": None, "market": "total"}, "value"),
    ({"tier": "promo", "market": "spread", "tags": ["practice", "lane:alt-lines"]}, "alt-lines"),
])
def test_lane_of(bet, lane):
    assert R.lane_of(bet) == lane


# ---------------------------------------------------------------------------
# One pick: what it claimed, and what the closing price says it was worth
# ---------------------------------------------------------------------------

def test_pick_metrics_of_a_boosted_single(ledger):
    _single(ledger)
    [b] = ledger.bets()
    m = R.pick_metrics(b)
    assert m["lane"] == "single-boost" and m["day"] == "2026-11-08"
    assert m["p"] == 0.5
    assert m["ev_claimed"] == pytest.approx(0.181818, abs=1e-6)       # 0.5 * 2.3636 - 1
    assert m["expected"] == pytest.approx(1.090909, abs=1e-5)          # $6 at +18.2%
    assert m["sd"] == pytest.approx(7.090908, abs=1e-5)                # 6 * 2.3636 * sqrt(.25)
    assert m["ev_close"] == pytest.approx(0.30, abs=1e-5)              # 0.55 * 2.3636 - 1: at the price paid
    assert m["clv_before"] == pytest.approx(0.05, abs=1e-5)            # 0.55 * 1.9091 - 1: the pick itself


def test_pick_metrics_fall_back_to_market_prob_and_have_no_close_without_one(ledger):
    _parlay(ledger)
    [b] = ledger.bets()
    m = R.pick_metrics(b)
    assert m["lane"] == "parlay-boost" and m["p"] == 0.301
    assert m["ev_claimed"] == pytest.approx(0.16186, abs=1e-5)
    assert m["sd"] == pytest.approx(5.311665, abs=1e-4)
    assert m["ev_close"] is None and m["clv_before"] is None


def test_a_close_at_another_number_is_not_a_price_check(ledger):
    b = ledger.place(sport="NBA", event="A @ B", market="total", selection="Over 222.5", line=222.5, price=2.39,
                     price_before=-108, stake=6, model_prob=0.5, event_date="2026-11-07")
    ledger.close(b["bet_id"], -110, close_line=224.5, close_other_price=-110)
    ledger.settle(b["bet_id"], "loss")
    assert R.pick_metrics(ledger.bets()[0])["ev_close"] is None


# ---------------------------------------------------------------------------
# A lane: results against the claim, and against the closing prices
# ---------------------------------------------------------------------------

def test_summarise_results_against_the_claim(ledger):
    _single(ledger)
    _parlay(ledger)
    s = R.summarise([R.pick_metrics(b) for b in ledger.bets()])
    assert (s["picks"], s["wins"], s["losses"], s["pushes"]) == (2, 1, 1, 0)
    assert s["staked"] == 9.0 and s["pnl"] == pytest.approx(5.18)
    assert s["with_prob"] == 2
    assert s["expected"] == pytest.approx(1.58, abs=0.005)            # 1.0909 + 0.4856
    assert s["sd"] == pytest.approx(8.86, abs=0.005)                  # sqrt(7.0909^2 + 5.3117^2)
    assert s["z"] == pytest.approx(0.407, abs=0.002)                  # (5.18 - 1.576) / 8.860
    assert s["wins_expected"] == pytest.approx(0.80, abs=0.005)       # 0.5 + 0.301
    assert s["z_wins"] == pytest.approx(0.293, abs=0.002)             # (1 - 0.801) / sqrt(.25 + .2104)
    assert s["z_zero"] == pytest.approx(0.599, abs=0.002)             # 5.18 / sqrt(36 * 1.3636 + 9 * 2.86)


def test_summarise_needs_two_closing_prices_for_a_t_stat(ledger):
    _single(ledger)
    _parlay(ledger)
    s = R.summarise([R.pick_metrics(b) for b in ledger.bets()])
    assert s["closes"] == 1 and s["ev_close_mean"] == pytest.approx(0.30, abs=1e-4)
    assert s["ev_close_t"] is None and s["clv_before_t"] is None
    assert s["expected_at_close"] == pytest.approx(1.80, abs=0.005)   # the $6 single at +30%


def test_summarise_the_closing_prices(ledger):
    _single(ledger)
    b = ledger.place(sport="NBA", event="A @ B", market="spread", selection="B -4.5", line=-4.5, price=2.363636,
                     price_before=-110, stake=6, model_prob=0.5, event_date="2026-11-09")
    ledger.close(b["bet_id"], 2.222222, close_other_price=1.818182)   # closed at a fair 45%
    ledger.settle(b["bet_id"], "loss")
    s = R.summarise([R.pick_metrics(x) for x in ledger.bets()])
    assert s["closes"] == 2
    assert s["ev_close_mean"] == pytest.approx(0.1818, abs=1e-4)      # (+30.0% and +6.4%) / 2
    assert s["ev_close_t"] == pytest.approx(1.538, abs=0.002)
    assert s["clv_before_mean"] == pytest.approx(-0.0455, abs=1e-4)   # (+5.0% and -14.1%) / 2
    assert s["clv_before_t"] == pytest.approx(-0.476, abs=0.002)


def test_summarise_counts_a_pick_without_a_probability_in_the_money_only(ledger):
    _single(ledger)
    b = ledger.place(sport="NBA", event="A @ B", market="moneyline", selection="B", price=2.5, price_before=2.0,
                     stake=4, event_date="2026-11-09")
    ledger.settle(b["bet_id"], "loss")
    s = R.summarise([R.pick_metrics(x) for x in ledger.bets()])
    assert s["picks"] == 2 and s["with_prob"] == 1 and s["pnl"] == pytest.approx(4.18)
    assert s["z"] == pytest.approx((8.18 - 1.0909) / 7.0909, abs=0.002)   # the priced pick alone


# ---------------------------------------------------------------------------
# The gate: fixed rules for what a lane has earned
# ---------------------------------------------------------------------------

def _lane(**kw):
    base = dict(picks=20, with_prob=20, closes=20, ev_close_mean=0.15, ev_close_t=3.0, z=0.2, z_wins=0.1)
    base.update(kw)
    return base


NO_CLOSES = dict(closes=0, ev_close_mean=None, ev_close_t=None)


def test_gate_collects_until_there_are_enough_closing_prices():
    g = R.gate("single-boost", _lane(closes=12))
    assert g["status"] == "collecting" and "18 more closing prices" in g["why"]


def test_gate_proves_a_lane_on_closing_prices():
    assert R.gate("single-boost", _lane(picks=35, closes=R.MIN_CLOSES, ev_close_mean=0.12, ev_close_t=4.0))["status"] == "proven"


def test_gate_keeps_collecting_while_a_positive_edge_is_still_uncertain():
    assert R.gate("single-boost", _lane(closes=30, ev_close_mean=0.05, ev_close_t=1.4))["status"] == "collecting"


def test_gate_stops_a_lane_the_closing_prices_say_loses():
    g = R.gate("parlay-boost", _lane(closes=30, ev_close_mean=-0.03, ev_close_t=-1.5))
    assert g["status"] == "stopped" and "-3.0%" in g["why"]


def test_gate_watches_a_lane_whose_edge_at_the_close_is_below_the_bar():
    assert R.gate("single-boost", _lane(closes=35, ev_close_mean=0.01, ev_close_t=0.4))["status"] == "watch"


def test_gate_watches_a_lane_whose_results_fall_far_short_of_the_claim():
    assert R.gate("single-boost", _lane(picks=45, with_prob=45, closes=12, z=-2.2))["status"] == "watch"


def test_gate_stops_a_lane_that_wins_far_less_often_than_it_claimed():
    g = R.gate("sgp-boost", _lane(picks=45, with_prob=45, z_wins=-2.7, **NO_CLOSES))
    assert g["status"] == "stopped" and "wins" in g["why"]


def test_gate_judges_a_lane_without_closing_prices_on_results():
    g = R.gate("sgp-boost", _lane(picks=16, with_prob=16, **NO_CLOSES))
    assert g["status"] == "collecting" and "84 more graded picks" in g["why"]
    assert R.gate("sgp-boost", _lane(picks=100, with_prob=100, z=-0.3, z_wins=-0.2, **NO_CLOSES))["status"] == "proven"
    assert R.gate("sgp-boost", _lane(picks=100, with_prob=100, z=-1.6, z_wins=-1.2, **NO_CLOSES))["status"] == "watch"


def test_gate_leaves_fun_picks_as_entertainment():
    assert R.gate("fun", _lane())["status"] == "entertainment"
    assert R.gate("fun-parlay", _lane(closes=40, ev_close_mean=-0.05, ev_close_t=-3.0))["status"] == "entertainment"


# ---------------------------------------------------------------------------
# The whole review, the page's scorecard and the CLI
# ---------------------------------------------------------------------------

def _mixed(L):
    _single(L)                                                          # Nov 8, single-boost, won
    _parlay(L, tags=["practice", "p-imputed"])                          # Nov 18, parlay-boost, lost
    L.place(sport="NBA", event="A @ B", market="moneyline", selection="B", price=130, stake=2, model_prob=0.43,
            tier="entertainment", event_date="2026-11-20")              # still open
    v = L.place(sport="NBA", event="2-leg", market="parlay", selection="X + Y", price=3.47, price_before=3.67 - 1,
                stake=2, market_prob=0.256, event_date="2026-11-19")
    L.void(v["bet_id"], "replaced: the token needs three legs")


def test_advice_review_groups_graded_picks_by_lane(ledger):
    _mixed(ledger)
    rep = R.advice_review(ledger.bets(), as_of="2026-11-20")
    assert rep["since"] == "2026-11-08" and rep["as_of"] == "2026-11-20"
    assert set(rep["lanes"]) == {"single-boost", "parlay-boost"}       # the open and the voided pick are not graded
    assert rep["overall"]["picks"] == 2 and rep["open"] == 1 and rep["imputed"] == 1
    assert rep["lanes"]["single-boost"]["gate"]["status"] == "collecting"
    assert rep["last_7_days"]["picks"] == 1 and rep["last_30_days"]["picks"] == 2    # Nov 14-20: the parlay only


def test_advice_review_of_an_empty_ledger():
    rep = R.advice_review([])
    assert rep["overall"]["picks"] == 0 and rep["lanes"] == {} and rep["since"] is None
    assert R.page_card(rep, [])["series"] == []


def test_page_card_has_the_running_totals_and_plain_labels(ledger):
    _mixed(ledger)
    bets = ledger.bets()
    card = R.page_card(R.advice_review(bets, as_of="2026-11-20"), bets, updated_at="2026-11-20T16:00:00+00:00")
    assert card["updatedAt"] == "2026-11-20T16:00:00+00:00" and card["since"] == "2026-11-08"
    assert card["series"] == [{"d": "2026-11-08", "pnl": 8.18, "expected": 1.09, "sd": 7.09},
                              {"d": "2026-11-18", "pnl": 5.18, "expected": 1.58, "sd": 8.86}]
    assert card["overall"]["pnl"] == 5.18 and card["overall"]["evClosePct"] == 30.0
    lane = card["lanes"][0]                                             # most money staked first
    assert (lane["lane"], lane["label"], lane["statusLabel"]) == ("single-boost", "Boosted single bets", "Too early to judge")
    assert lane["evClosePct"] == 30.0 and lane["closes"] == 1 and "29 more closing prices" in lane["why"]
    assert "real" not in card


def test_a_paper_test_idea_is_its_own_bet_type_with_a_plain_label(ledger):
    """A no-boost idea on paper: a regular-price bet tagged with its lane, judged by the same gate."""
    b = ledger.place(sport="NBA", event="Jazz @ Spurs", market="total", selection="Over 227.5", line=227.5, price=-108,
                     stake=1, market_prob=0.535, event_date="2026-12-02", tags=["practice", "lane:slow-line"])
    ledger.close(b["bet_id"], 1.818182, close_other_price=2.222222)
    ledger.settle(b["bet_id"], "win")
    bets = ledger.bets()
    card = R.page_card(R.advice_review(bets, as_of="2026-12-03"), bets)
    lane = card["lanes"][0]
    assert (lane["lane"], lane["label"]) == ("slow-line", "Slow regular lines (paper test)")
    assert lane["status"] == "collecting" and "29 more closing prices" in lane["why"]
    assert R.LABELS["early-line"] == "Early lines (paper test)"


def test_cli_review(tmp_path, capsys):
    L = Ledger(str(tmp_path / "practice.jsonl"))
    _mixed(L)
    real = Ledger(str(tmp_path / "bets.jsonl"))
    b = real.place(sport="NBA", event="Warriors @ Kings", market="moneyline", selection="Warriors", price=186,
                   price_before=124, stake=10, model_prob=0.42, event_date="2026-10-30")
    real.settle(b["bet_id"], "win")
    args = ["review", "--ledger", str(tmp_path / "practice.jsonl"), "--real", str(tmp_path / "bets.jsonl"),
            "--profile", EXAMPLE, "--as-of", "2026-11-20"]
    assert main(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["lanes"]["parlay-boost"]["picks"] == 1 and out["overall"]["pnl"] == 5.18
    assert main(args + ["--format", "card"]) == 0
    card = json.loads(capsys.readouterr().out)
    assert card["real"] == {"bets": 1, "wins": 1, "losses": 0, "pushes": 0, "staked": 10.0, "pnl": 18.6}
    assert [x["lane"] for x in card["lanes"]] == ["single-boost", "parlay-boost"]
    assert main(args + ["--format", "md"]) == 0
    md = capsys.readouterr().out
    assert "Boosted single bets" in md and "Too early to judge" in md and "+30.0%" in md
    assert main(args + ["--format", "card"]) == 0
    card = json.loads(capsys.readouterr().out)
    risk = card["risk"]                                     # the example profile: $1,000 bankroll
    assert (risk["bankroll"], risk["maxBet"], risk["maxDay"]) == (1000.0, 30.0, 100.0)
    assert risk["status"] == "ok" and risk["dailyStop"] == 50.0
