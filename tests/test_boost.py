import io
import json
from pathlib import Path

import pytest

from betlab.boost import (
    bonus_bet_value,
    boost_ev,
    breakeven_boost,
    covered,
    from_scan_rows,
    implied_profit_boost,
    min_base_american,
    min_base_decimal,
    no_sweat_ev,
    parse_boost,
    profit_boosted_decimal,
    rank_for_token,
)
from betlab.cli import main
from betlab.ledger import Ledger
from betlab.odds import OddsError, american_to_decimal, devig_american, ev
from betlab.profile import DEFAULTS

M110 = american_to_decimal(-110)
USER = dict(DEFAULTS, bankroll=175.98)          # an odd-sized bankroll, so rounding and the caps are exercised
COIN = {"label": "Indiana ML", "price": -110, "p_win": 0.5, "market": "moneyline", "game": "OSU @ IND"}
# an explicit profile, so CLI results do not depend on a local config/profile.json
EXAMPLE = str(Path(__file__).resolve().parent.parent / "config" / "profile.example.json")


# ---------------------------------------------------------------------------
# The math of one promo
# ---------------------------------------------------------------------------

def test_fifty_percent_boost_on_a_fair_minus_110():
    D = profit_boosted_decimal(M110, 0.5)
    assert D == pytest.approx(2.363636, abs=1e-6)                   # -110 -> +136
    assert boost_ev(0.5, M110, 0.5) == pytest.approx(0.181818, abs=1e-6)
    assert boost_ev(0.5, M110, 0.5) == pytest.approx(ev(0.5, D))
    assert 1 / D == pytest.approx(0.4231, abs=1e-4)                  # stays +EV down to 42.3%


def test_break_even_boost():
    assert breakeven_boost(0.5, M110) == pytest.approx(0.100, abs=1e-9)
    assert breakeven_boost(0.48, M110) == pytest.approx(0.19167, abs=1e-5)
    assert breakeven_boost(0.53, M110) == 0.0                        # already +EV
    assert boost_ev(0.48, M110, breakeven_boost(0.48, M110)) == pytest.approx(0.0, abs=1e-12)


@pytest.mark.parametrize("american", [-200, -110, 100, 250, 600])
@pytest.mark.parametrize("b", [0.25, 0.5, 1.0])
def test_a_fair_bet_gains_b_times_one_minus_p(american, b):
    d = american_to_decimal(american)
    p = 1 / d
    assert boost_ev(p, d, b) == pytest.approx(b * (1 - p), abs=1e-12)


@pytest.mark.parametrize("p,b,m,pp", [(0.5, 0.5, 0.02, 0.0), (0.3, 0.25, 0.04, 0.0), (0.48, 1.0, 0.08, 0.04),
                                      (0.62, 0.3, 0.0, 0.02)])
def test_min_base_round_trips_to_exactly_min_ev(p, b, m, pp):
    assert boost_ev(p, min_base_decimal(p, b, m, pp), b, pp) == pytest.approx(m, abs=1e-12)


def test_min_base_american():
    assert min_base_american(0.5, 0.5, 0.0) == "-150"                # D = 2.0 needs d = 1 + 1/1.5
    # d = 1.7 is -142.86: rounded toward the better price, so the number shown clears the bar
    assert min_base_american(0.5, 0.5, 0.025) == "-142"
    assert boost_ev(0.5, american_to_decimal(-142), 0.5) >= 0.025 > boost_ev(0.5, american_to_decimal(-143), 0.5)


def test_pushes_return_the_stake():
    # -110 spread on a key number: win 48%, push 4%, lose 48%
    D = profit_boosted_decimal(M110, 0.5)
    assert boost_ev(0.48, M110, 0.5, 0.04) == pytest.approx(0.48 * (D - 1) - 0.48)
    assert breakeven_boost(0.48, M110, 0.04) == pytest.approx(0.100, abs=1e-9)   # 19.2% without the push
    out = rank_for_token([{"label": "DAL -3", "price": -110, "p_win": 0.48, "p_push": 0.04}], 0.5, USER)
    assert out["best"]["breakeven_p"] == pytest.approx(round(0.96 / D, 4))
    assert out["best"]["p_lose"] == 0.48


def test_no_sweat_and_bonus_bet_formulas():
    assert no_sweat_ev(0.5, M110) == pytest.approx(-1 / 22 + 0.5 * 0.65)         # +28%
    assert no_sweat_ev(0.5, M110) == pytest.approx(0.27955, abs=1e-5)
    assert no_sweat_ev(0.48, M110, 0.6, 0.04) == pytest.approx(ev(0.48, M110, 0.04) + 0.48 * 0.6)
    p = devig_american([300, -350])[0]
    assert bonus_bet_value(p, 4.0) == pytest.approx(0.7297, abs=1e-4)            # +300/-350
    assert bonus_bet_value(0.45, 2.0, 0.1) == pytest.approx(0.45 / 0.9)          # pushed bonus reused
    with pytest.raises(OddsError):
        no_sweat_ev(0.5, M110, conversion=1.0)


def test_parse_and_implied_boost():
    assert parse_boost("50%") == parse_boost("50") == parse_boost(0.5) == 0.5
    assert parse_boost("100%") == parse_boost("1") == 1.0
    assert parse_boost("200%") == 2.0 and parse_boost("5.5") == pytest.approx(0.055) and parse_boost("6") == 0.06
    for ambiguous in ("2", "5", "1.5"):                                 # 2% or 200%? refuse, don't guess
        with pytest.raises(OddsError, match="ambiguous"):
            parse_boost(ambiguous)
    with pytest.raises(OddsError):
        parse_boost("-10%")
    assert implied_profit_boost(american_to_decimal(-125), 2.0) == pytest.approx(0.25)


# ---------------------------------------------------------------------------
# Ranking the uses of a token
# ---------------------------------------------------------------------------

def test_profile_defaults_stake_the_three_percent_cap():
    out = rank_for_token([COIN], 0.5, USER)
    b = out["best"]
    assert out["kind"] == "profit" and out["boost"] == 0.5 and out["bankroll"] == 175.98
    assert b["boosted_american"] == "+136" and b["boosted_ev_pct"] == 18.18 and b["ev_pct"] == -4.55
    assert b["breakeven_p"] == 0.4231 and b["breakeven_boost_pct"] == 10.0
    assert b["stake"] == 5.0 and b["capped_by"] == ["max_bet_pct"]           # quarter Kelly $5.87 > 3% cap
    assert b["full_kelly_pct"] == pytest.approx(13.33, abs=0.01)
    assert b["expected_dollars"] == 0.91 and b["win_profit"] == 6.82
    assert b["min_ev_pct"] == 2.5 and b["skip_if_base_worse_than"] == "-142"   # moneyline bar 2.5%
    assert "Indiana ML at -110, boosted to +136" in out["note"] and "$0.91" in out["note"]


def test_two_leg_parlay_boosts_the_whole_profit():
    legs = [{"p_win": 0.5, "price": -110, "game": "g1"}, {"p_win": 0.5, "price": -110, "game": "g2"}]
    out = rank_for_token([{"label": "2-leg", "legs": legs}], 0.5, USER)
    r = out["best"]
    assert r["market"] == "parlay" and r["n_legs"] == 2 and r["p_win"] == 0.25
    assert r["decimal"] == pytest.approx(3.6446, abs=1e-4)
    assert r["boosted_decimal"] == pytest.approx(1 + (M110 ** 2 - 1) * 1.5, abs=1e-4)
    assert r["boosted_ev_pct"] == pytest.approx(100 * (0.25 * (1 + (M110 ** 2 - 1) * 1.5) - 1), abs=0.01)
    assert r["min_ev_pct"] == 8.0                                               # the parlay bar
    assert r["stake"] == 2.0                                                    # quarter Kelly, under the cap


def test_same_game_legs_need_a_joint_probability():
    legs = [{"p_win": 0.5, "price": -110, "game": "g1"}, {"p_win": 0.55, "price": -120, "game": "g1"}]
    out = rank_for_token([{"label": "SGP", "legs": legs}], 0.5, USER)
    assert out["best"] is None and "same-game legs are correlated" in out["ineligible"][0]["reason"]
    sgp = {"label": "SGP", "legs": legs, "p_win": 0.30, "price": 250, "market": "sgp"}
    r = rank_for_token([sgp], 0.5, USER)["best"]
    assert r["market"] == "sgp" and r["boosted_american"] == "+375" and r["boosted_ev_pct"] == pytest.approx(42.5)


def test_same_game_legs_need_the_books_sgp_price_too():
    """The product of the legs' prices (+264 here) is not what DK/FD pay on correlated legs."""
    legs = [{"price": -110, "game": "A"}, {"price": -110, "game": "A"}]
    out = rank_for_token([{"label": "SGP", "legs": legs, "p_win": 0.30, "market": "sgp"}], 0.5, USER)
    assert out["best"] is None and out["ranked"] == [] and out["below_bar"] == []
    assert "the book's SGP price" in out["ineligible"][0]["reason"]


def test_parlay_legs_that_can_push_are_refused():
    legs = [{"p_win": 0.48, "p_push": 0.04, "price": -110}, {"p_win": 0.5, "price": -110}]
    out = rank_for_token([{"label": "2-leg", "legs": legs}], 0.5, USER)
    assert out["ranked"] == [] and "can push" in out["ineligible"][0]["reason"]


def test_same_game_legs_are_found_however_the_game_is_written():
    """'TCU @ Baylor' and 'Baylor vs TCU' are one game: the product of the legs is not its chance."""
    legs = [{"p_win": 0.5, "price": -110, "game": "TCU @ Baylor"},
            {"p_win": 0.55, "price": -120, "game": "Baylor vs TCU"}]
    out = rank_for_token([{"label": "SGP", "legs": legs}], 0.5, USER)
    assert out["best"] is None and out["ranked"] == [] and out["below_bar"] == []
    assert "same-game legs are correlated" in out["ineligible"][0]["reason"]


def test_a_parlay_leg_without_a_game_is_not_priced_as_independent():
    legs = [{"p_win": 0.5, "price": -110, "game": "g1"}, {"p_win": 0.5, "price": -110}]
    out = rank_for_token([{"label": "2-leg", "legs": legs}], 0.5, USER)
    assert out["best"] is None and out["ranked"] == [] and out["below_bar"] == []
    assert "no game" in out["ineligible"][0]["reason"]
    # the joint chance and the book's own price need no leg games
    ok = rank_for_token([{"label": "2-leg", "legs": legs, "p_win": 0.25, "price": 264}], 0.5, USER)
    assert ok["best"]["label"] == "2-leg" and ok["best"]["p_win"] == 0.25


def test_a_parlay_leg_that_can_push_is_refused_when_a_scan_row_calls_it_push():
    legs = [{"p_win": 0.48, "push": 0.04, "price": -110, "game": "g1"},
            {"p_win": 0.5, "price": -110, "game": "g2"}]
    out = rank_for_token([{"label": "2-leg", "legs": legs}], 0.5, USER)
    assert out["ranked"] == [] and "can push" in out["ineligible"][0]["reason"]


def test_minimum_odds():
    cands = [{"label": "Fav -250", "price": -250, "p_win": 0.72},
             {"label": "Fav -200", "price": -200, "p_win": 0.67}]
    out = rank_for_token(cands, 0.5, USER)
    assert [r["label"] for r in out["ineligible"]] == ["Fav -250"]
    assert "shorter than -200" in out["ineligible"][0]["reason"]
    assert [r["label"] for r in out["ranked"]] == ["Fav -200"]
    assert len(rank_for_token(cands, 0.5, USER, min_price=None)["ranked"]) == 2
    assert rank_for_token(cands, 0.5, USER, min_price="-300")["ineligible"] == []


def test_max_wager_caps_the_stake():
    big = dict(DEFAULTS, bankroll=1000.0)                                     # 3% cap = $30
    assert rank_for_token([COIN], 0.5, big)["best"]["stake"] == 30.0
    r = rank_for_token([COIN], 0.5, big, max_wager=25)["best"]
    assert r["stake"] == 25.0 and r["capped_by"] == ["max_bet_pct", "max_wager"]
    assert r["expected_dollars"] == pytest.approx(25 * 0.181818, abs=0.01)
    assert rank_for_token([COIN], 0.5, big, max_wager=7.5)["best"]["stake"] == 7.0   # rounds down to $1


def test_ranking_prefers_expected_dollars_over_ev_percent():
    cands = [{"label": "Longshot +600", "price": 600, "p_win": 0.14},   # EV 40%, but Kelly stakes $1
             COIN,                                                       # EV 18.2% on $5
             {"label": "Dog +150", "price": 150, "p_win": 0.40}]        # EV 30% on $5
    out = rank_for_token(cands, 0.5, USER)
    assert [r["label"] for r in out["ranked"]] == ["Dog +150", "Indiana ML", "Longshot +600"]
    assert [r["expected_dollars"] for r in out["ranked"]] == [1.5, 0.91, 0.4]
    assert out["ranked"][2]["boosted_ev_pct"] == 40.0 and out["ranked"][2]["stake"] == 1.0


def test_props_use_the_prop_kelly_multiplier():
    prop = {"label": "Anytime TD", "price": 100, "p_win": 0.5, "market": "prop"}
    assert rank_for_token([prop], 0.25, USER)["best"]["stake"] == 2.0           # 0.15 x 10% Kelly
    assert rank_for_token([dict(prop, market="spread")], 0.25, USER)["best"]["stake"] == 4.0   # 0.25 x


def test_existing_exposure_limits_the_stake():
    r = rank_for_token([COIN], 0.5, USER, exposed={"__day__": 0.09})["best"]
    assert r["stake"] == 1.0 and "max_daily_pct" in r["capped_by"]
    out = rank_for_token([COIN], 0.5, USER, exposed={"__day__": 0.10})
    assert out["best"] is None and out["ranked"][0]["stake"] == 0.0 and "no room" in out["note"]


def test_ties_keep_input_order_and_empty_input():
    twin = dict(COIN, label="Indiana ML (FanDuel)")
    assert rank_for_token([COIN, twin], 0.5, USER)["best"]["label"] == "Indiana ML"
    assert rank_for_token([twin, COIN], 0.5, USER)["best"]["label"] == "Indiana ML (FanDuel)"
    out = rank_for_token([], 0.5, USER)
    assert out["best"] is None and out["ranked"] == [] and out["note"] == "No candidates to price."


def test_nothing_clears_the_bar_means_let_it_expire():
    out = rank_for_token([dict(COIN, p_win=0.42)], 0.5, USER)                  # EV -0.7% after the boost
    assert out["best"] is None and out["ranked"] == []
    assert out["below_bar"][0]["skip_if_base_worse_than"] == "-104"   # bet only at -104 or better
    assert "let it expire" in out["note"]


def test_note_never_rounds_a_miss_up_to_the_bar():
    out = rank_for_token([dict(COIN, price=-143)], 0.5, USER)                   # boosted EV 2.448% < 2.5%
    assert out["best"] is None and out["below_bar"][0]["boosted_ev_pct"] == 2.45
    assert "(+2.45% vs the 2.5% bar)" in out["note"] and "-142" == out["below_bar"][0]["skip_if_base_worse_than"]


def test_bad_rows_are_reported_not_raised():
    out = rank_for_token([{"label": "no price", "p_win": 0.5}, {"label": "p>1", "price": -110, "p_win": 1.2}],
                         0.5, USER)
    assert [r["label"] for r in out["ineligible"]] == ["no price", "p>1"]
    with pytest.raises(ValueError):
        rank_for_token([COIN], None, USER)
    with pytest.raises(ValueError):
        rank_for_token([COIN], 0.5, USER, kind="free")


def test_odds_boost_takes_the_boosted_price():
    special = {"label": "1+ point scored", "price": 100, "price_before": -400, "p_win": 0.8, "market": "prop"}
    # an odds boost has no minimum odds unless the promo states one (the CLI passes none)
    r = rank_for_token([special], None, USER, kind="odds", max_wager=25, min_price=None)["best"]
    assert r["boosted_american"] == "+100" and r["price_american"] == "-400"
    assert r["boosted_ev_pct"] == 60.0 and r["ev_pct"] == 0.0
    assert r["implied_boost_pct"] == 300.0 and r["breakeven_p"] == 0.5
    assert r["skip_if_boosted_worse_than"] == "-333"                             # 4% prop bar at p 0.8
    assert r["stake"] == 5.0                                                     # 3% cap binds before $25
    floored = rank_for_token([special], None, USER, kind="odds", min_price=-200)["best"]
    assert floored["skip_if_boosted_worse_than"] == "-200"                       # never shorter than the floor
    no_before = rank_for_token([{"label": "x", "price": 100, "p_win": 0.8}], None, USER, kind="odds")["best"]
    assert no_before["ev_pct"] is None and no_before["boosted_ev_pct"] == 60.0


def test_no_sweat_kind():
    out = rank_for_token([COIN], None, USER, kind="nosweat", max_wager=25)
    r = out["best"]
    assert r["boosted_ev_pct"] == pytest.approx(27.95, abs=0.01)
    assert r["stake"] == 5.0 and r["expected_dollars"] == 1.40                  # $5 at -110: +$1.40
    assert r["breakeven_p"] == pytest.approx(0.35 / (M110 - 0.65), abs=1e-4)
    assert "bonus bet, not cash" in out["note"] and out["conversion"] == 0.65


def test_bonus_kind_skips_longshots_by_default():
    p300 = devig_american([300, -350])[0]
    cands = [{"label": "+300", "price": 300, "p_win": p300}, {"label": "+800", "price": 800, "p_win": 0.10},
             COIN, {"label": "+200", "price": 200, "p_win": devig_american([200, -225])[0]}]
    out = rank_for_token(cands, None, USER, kind="bonus", max_wager=10)
    assert [r["label"] for r in out["ineligible"]] == ["+300", "+800"]          # below the 25% floor
    assert out["best"]["label"] == "+200" and out["best"]["stake"] == 10.0
    assert out["best"]["expected_dollars"] == pytest.approx(10 * 2 * devig_american([200, -225])[0], abs=0.01)
    assert out["best"]["stake_pct"] is None                                     # not bankroll money
    unfloored = rank_for_token(cands, None, USER, kind="bonus", max_wager=10, min_p_win=0.0)
    assert unfloored["best"]["label"] == "+800" and unfloored["best"]["expected_dollars"] == 8.0


def test_covered_keeps_the_tokens_games_sports_and_start_times():
    cands = [dict(COIN, game="Ohio St @ Indiana", sport="ncaaf", start="2026-10-17T16:00Z"),
             dict(COIN, label="Late", game="BYU @ Utah", sport="ncaaf", start="2026-10-18T03:30Z"),
             dict(COIN, label="NFL", game="Panthers @ Eagles", sport="nfl", start="2026-10-18T17:00Z"),
             dict(COIN, label="No time", game="Notre Dame @ BYU", sport="ncaaf")]
    kept, dropped = covered(cands, games=["Ohio State @ Indiana"])          # 'St' / 'State' and case ignored
    assert [c["label"] for c in kept] == ["Indiana ML"] and dropped == {"not one of the promo's games": 3}
    kept, dropped = covered(cands, sports=["NCAAF"], before="2026-10-18T02:00-04:00")    # 2 AM ET token expiry
    assert [c["label"] for c in kept] == ["Indiana ML", "Late"]
    assert dropped == {"not the promo's sport": 1, "no start time to check against the expiry": 1}
    kept, dropped = covered(cands, before="2026-10-17T20:00Z")
    assert dropped["starts after the promo expires"] == 2
    assert covered(cands) == (cands, {})
    with pytest.raises(ValueError):
        covered(cands, before="tonight")


@pytest.mark.parametrize("want", ["Ohio State @ Indiana", "Indiana vs Ohio St.", "ohio st at indiana",
                                  "Ohio State - Indiana", "Indiana"])
def test_covered_matches_the_game_however_it_is_written(want):
    kept, _ = covered([dict(COIN, game="Ohio St @ Indiana")], games=[want])
    assert len(kept) == 1


@pytest.mark.parametrize("want,other", [("Texas @ Oklahoma", "North Texas @ Oklahoma St"),
                                        ("Kansas @ Iowa", "Kansas @ Iowa State"),
                                        ("Michigan @ Ohio", "Michigan @ Ohio State"), ("Texas", "North Texas @ Rice")])
def test_covered_never_keeps_a_different_game(want, other):
    assert covered([dict(COIN, game=other)], games=[want])[0] == []


def test_expiry_without_an_offset_is_local_time():
    cands = [dict(COIN, label="9 PM ET", game="San José St @ UTEP", start="2026-10-18T01:00Z"),
             dict(COIN, label="Noon ET", game="Ohio St @ Indiana", start="2026-10-17T16:00Z")]
    kept, dropped = covered(cands, before="2026-10-17T23:59")             # "expires 11:59 PM ET"
    assert [c["label"] for c in kept] == ["9 PM ET", "Noon ET"] and dropped == {}
    assert len(covered(cands, before="2026-10-17")[0]) == 2                # a date alone: the whole day
    kept, dropped = covered(cands, before="2026-10-17T20:00")              # 8 PM ET
    assert [c["label"] for c in kept] == ["Noon ET"] and dropped == {"starts after the promo expires": 1}
    assert len(covered(cands, before="2026-10-17T23:59", tz="UTC")[0]) == 1


def test_skip_price_never_shorter_than_the_tokens_minimum():
    fav = {"label": "Fav ML", "price": -150, "p_win": 0.75, "market": "moneyline"}
    assert rank_for_token([fav], 0.5, USER)["best"]["skip_if_base_worse_than"] == "-200"        # -409 unfloored
    assert rank_for_token([fav], 0.5, USER, min_price=None)["best"]["skip_if_base_worse_than"] == "-409"


def test_exposure_on_the_same_game_counts_however_it_is_spelled():
    big = dict(DEFAULTS, bankroll=200.0)
    row = dict(COIN, label="Over 45.5", game="San José St @ UTEP", sport="ncaaf", market="total")
    for logged in ("San Jose St @ UTEP", "San Jose State at UTEP", "UTEP vs San José St."):
        r = rank_for_token([row], 0.5, big, exposed={f"game:{logged}": 0.04})["ranked"][0]
        assert r["stake"] == 0.0 and "max_game_pct" in r["capped_by"]
    r = rank_for_token([row], 0.5, big, exposed={"sport:ncaaf": 0.08})["ranked"][0]
    assert r["stake"] == 0.0 and "max_sport_pct" in r["capped_by"]


def test_scan_rows_become_candidates():
    rows = [{"game": "Nevada @ N Dakota St", "start": "2026-10-17T23:00Z", "market": "spread", "side": "away",
             "pick": "Nevada +14.5", "dk": -108.0, "p": 0.535, "push": 0.0, "ev_pct": 3.04, "exact_strike": True}]
    c = from_scan_rows(rows, sport="NCAAF")[0]
    assert c["label"] == "Nevada +14.5" and c["price"] == -108.0 and c["p_win"] == 0.535
    assert c["sport"] == "NCAAF" and c["book"] == "DraftKings" and c["exact_strike"] is True
    r = rank_for_token([c], 0.5, USER)["best"]
    assert r["boosted_american"] == "+139" and r["stake"] == 5.0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _boost_cli(capsys, tmp_path, *argv):
    """``betlab boost`` with the example profile and an empty ledger (not the local one)."""
    code = main(["boost", *argv, "--profile", EXAMPLE, "--ledger", str(tmp_path / "bets.jsonl")])
    return code, json.loads(capsys.readouterr().out)


def test_cli_boost_one_bet(capsys, tmp_path):
    code, out = _boost_cli(capsys, tmp_path, "--p", "0.5", "--price", "-110", "--boost", "50%", "--bankroll", "175.98")
    assert code == 0 and out["kind"] == "profit" and out["boost"] == 0.5 and out["min_price"] == "-200"
    assert out["best"]["stake"] == 5.0 and out["best"]["boosted_american"] == "+136"
    assert out["best"]["boosted_ev_pct"] == 18.18 and out["profile"] == EXAMPLE and out["exposed_today"] == {}


def test_cli_min_price_is_a_profit_token_rule(capsys, tmp_path):
    """'-250, was -400' is a fixed odds boost: no -200 floor unless the promo states one."""
    args = ("--kind", "odds", "--p", "0.8", "--price", "-250", "--price-before", "-400", "--market", "prop",
            "--bankroll", "175.98")
    code, out = _boost_cli(capsys, tmp_path, *args)
    assert code == 0 and out["min_price"] is None and out["best"]["boosted_ev_pct"] == 12.0
    code, out = _boost_cli(capsys, tmp_path, *args, "--min-price", "-200")
    assert out["best"] is None and "shorter than -200" in out["ineligible"][0]["reason"]


def test_cli_boost_reads_todays_exposure_and_stop_loss(capsys, tmp_path):
    L = Ledger(str(tmp_path / "bets.jsonl"))
    b = L.place(sport="NCAAF", event="OSU @ IND", market="spread", selection="Indiana +3.5", price=-110, stake=16)
    code, out = _boost_cli(capsys, tmp_path, "--p", "0.5", "--price", "-110", "--boost", "50%", "--bankroll", "175.98")
    assert out["exposed_today"]["__day__"] == pytest.approx(16 / 175.98, abs=1e-6)
    assert out["best"]["stake"] == 1.0 and "max_daily_pct" in out["best"]["capped_by"]    # $17.59 a day
    L.settle(b["bet_id"], "loss")                                       # -$16 today: past the 5% daily stop
    code, out = _boost_cli(capsys, tmp_path, "--p", "0.5", "--price", "-110", "--boost", "50%", "--bankroll", "175.98")
    assert code == 0 and out["best"] is None and "daily stop-loss" in out["stop_loss"]
    assert "Skip promos today" in out["note"]


def test_cli_boost_list_drops_thin_and_interpolated_fair_prices(capsys, tmp_path):
    """A list gets the scan's own rule: a thin quote, or a line between two strikes, is no fair price,
    for a single bet or for one leg of a parlay."""
    thin = dict(COIN, label="Thin ML", p_win=0.60, liquid=False)
    between = dict(COIN, label="Between", p_win=0.60, exact_strike=False)
    parlay = {"label": "2-leg", "legs": [dict(COIN, game="A @ B", exact_strike=False), dict(COIN, game="C @ D")]}
    f = tmp_path / "cands.json"
    f.write_text(json.dumps([thin, between, parlay, COIN]))
    code, out = _boost_cli(capsys, tmp_path, "--json", str(f), "--boost", "50%", "--bankroll", "175.98")
    assert code == 0 and out["best"]["label"] == "Indiana ML"
    assert [r["label"] for r in out["ranked"]] == ["Indiana ML"] and out["below_bar"] == []
    assert out["filtered_out"] == {"thin Kalshi quote (not a fair price)": 1,
                                   "line between two Kalshi strikes (interpolated)": 2}
    f.write_text(json.dumps([dict(COIN, label="Wrong game?", p_win=0.60, suspect=True), COIN]))
    code, out = _boost_cli(capsys, tmp_path, "--json", str(f), "--boost", "50%", "--bankroll", "175.98")
    assert out["best"]["label"] == "Indiana ML" and len(out["ranked"]) == 1
    assert list(out["filtered_out"]) == ["exchange price over 5 points from the book's own (check the game, "
                                         "the line and the news)"]


def test_cli_one_bet_takes_its_game_and_sport_for_the_caps(capsys, tmp_path):
    """$8 already on TCU @ Baylor fills the 4% game cap of a $200 bankroll, however the game is written."""
    L = Ledger(str(tmp_path / "bets.jsonl"))
    L.place(sport="NCAAF", event="TCU at Baylor", market="spread", selection="Baylor -4.5", price=-110, stake=8)
    one = ("--p", "0.5", "--price", "-110", "--boost", "50%", "--bankroll", "200", "--label", "TCU +4.5")
    code, out = _boost_cli(capsys, tmp_path, *one, "--game", "TCU @ Baylor", "--sport", "ncaaf")
    r = out["ranked"][0]
    assert code == 0 and out["best"] is None and r["stake"] == 0.0 and "max_game_pct" in r["capped_by"]
    assert r["game"] == "TCU @ Baylor" and "warnings" not in out and "filtered_out" not in out
    code, out = _boost_cli(capsys, tmp_path, *one)                     # untagged: the game cap cannot apply
    assert out["best"]["stake"] == 6.0 and out["best"]["capped_by"] == ["max_bet_pct"]
    assert any("per-game cap could not be checked" in w for w in out["warnings"])
    # --before needs the bet's --start to be checked; it never drops the only bet unasked
    code, out = _boost_cli(capsys, tmp_path, *one, "--game", "Notre Dame @ BYU", "--before", "2026-10-17T20:00")
    assert out["ranked"][0]["stake"] == 6.0 and any("--start" in w for w in out["warnings"])
    code, out = _boost_cli(capsys, tmp_path, *one, "--game", "Notre Dame @ BYU", "--before", "2026-10-17T20:00",
                           "--start", "2026-10-18T01:00Z")                   # 9 PM ET, after the 8 PM expiry
    assert out["best"] is None and out["filtered_out"] == {"starts after the promo expires": 1}
    assert out["note"].startswith("None of the 1 candidates can take this promo (starts after the promo expires: 1)")
    code, out = _boost_cli(capsys, tmp_path, *one, "--game", "A @ B", "--game", "C @ D")
    assert code == 1 and "one --game" in out["message"]


def test_cli_stake_reads_todays_ledger_exposure(capsys, tmp_path, monkeypatch):
    """A boosted bet logged on the same game leaves only the rest of the 4% game cap for a value bet."""
    led = str(tmp_path / "bets.jsonl")
    Ledger(led).place(sport="NCAAF", event="TCU @ Baylor", market="spread", selection="TCU +4.5", price=136,
                      price_before=-110, stake=25)
    cand = [{"label": "Baylor -4.5", "p_win": 0.56, "price": "-110", "game": "Baylor vs TCU", "sport": "ncaaf",
             "market": "spread"}]

    def stake(*extra):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(cand)))
        main(["stake", "--json", "-", "--profile", EXAMPLE, *extra])
        return json.loads(capsys.readouterr().out)

    alone = stake("--ledger", str(tmp_path / "none.jsonl"))
    assert alone["plan"][0]["stake"] == 19.0 and alone["exposed_today"] == {}
    out = stake("--ledger", led)
    assert out["plan"][0]["stake"] == 15.0 and "max_game_pct" in out["plan"][0]["capped_by"]   # $40 on the game
    assert out["exposed_today"] == {"__day__": 0.025, "sport:NCAAF": 0.025, "game:baylor vs tcu": 0.025}
    # a promo bet on the same card, not yet logged, goes in --exposed on top of the ledger
    more = stake("--ledger", led, "--exposed", '{"game:TCU @ Baylor": 0.01}')
    assert more["plan"][0]["stake"] == 5.0 and more["exposed_today"]["game:baylor vs tcu"] == 0.035


def test_cli_negative_top_is_refused(capsys, tmp_path):
    with pytest.raises(SystemExit):
        main(["boost", "--p", "0.5", "--price", "-110", "--boost", "50%", "--top", "-1", "--profile", EXAMPLE,
              "--ledger", str(tmp_path / "bets.jsonl")])


def test_cli_boost_filters_to_the_tokens_games(capsys, tmp_path, monkeypatch):
    cands = [dict(COIN, game="Ohio State @ Indiana"), {"label": "Dog ML", "price": 150, "p_win": 0.4,
                                                       "market": "moneyline", "game": "B @ C"}]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(cands)))
    code, out = _boost_cli(capsys, tmp_path, "--json", "-", "--boost", "50%", "--game", "ohio st @ indiana",
                           "--bankroll", "175.98")
    assert code == 0 and out["best"]["label"] == "Indiana ML"           # Dog ML has more $ but no token
    assert out["filtered_out"] == {"not one of the promo's games": 1}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(cands)))   # a typo is not an empty slate
    code, out = _boost_cli(capsys, tmp_path, "--json", "-", "--boost", "50%", "--game", "Ohio @ Indiana State")
    assert out["best"] is None and out["note"].startswith(
        "None of the 2 candidates can take this promo (not one of the promo's games: 2). Check --game")


@pytest.mark.parametrize("data,msg", [({"bets": []}, "cannot read candidates"),      # {"candidates": [...]} is `shop` output
                                       ({"rows": [{"player": "Chuba Hubbard", "p_mid": 0.495}]}, "kalshi td rows"),
                                       ({"rows": [{"label": "X", "price": "-110", "p_mid": 0.5}], "rows_total": 9},
                                        "--all")])
def test_cli_boost_refuses_inputs_it_cannot_price(capsys, tmp_path, data, msg):
    f = tmp_path / "in.json"
    f.write_text(json.dumps(data))
    code, out = _boost_cli(capsys, tmp_path, "--json", str(f), "--boost", "50%")
    assert code == 1 and out["error"] == "ValueError" and msg in out["message"]


def test_cli_boost_json_from_stdin_trims_lists(capsys, monkeypatch, tmp_path):
    cands = [COIN, {"label": "Dog ML", "price": 150, "p_win": 0.4, "market": "moneyline", "game": "B @ C"},
             {"label": "Short", "price": -300, "p_win": 0.75, "market": "moneyline"}]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(cands)))
    code, out = _boost_cli(capsys, tmp_path, "--json", "-", "--boost", "0.5", "--max-wager", "25", "--top", "1",
                           "--bankroll", "175.98")
    assert code == 0 and len(out["ranked"]) == 1 and out["ranked_not_shown"] == 1
    assert out["best"]["label"] == "Dog ML"                                      # most dollars, not most EV%
    assert [r["label"] for r in out["ineligible"]] == ["Short"]                  # -300 is shorter than -200
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(cands)))
    code, out = _boost_cli(capsys, tmp_path, "--json", "-", "--boost", "0.5", "--min-price", "none", "--top", "0",
                           "--bankroll", "175.98")
    assert code == 0 and out["min_price"] is None and out["ineligible"] == [] and len(out["ranked"]) == 3


def test_cli_boost_needs_a_bet(capsys, tmp_path):
    code, out = _boost_cli(capsys, tmp_path, "--boost", "50%")
    assert code == 1 and out["error"] == "ValueError" and "--json" in out["message"]
