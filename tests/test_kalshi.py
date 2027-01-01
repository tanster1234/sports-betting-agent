"""Kalshi vs DraftKings scanner and anytime-TD board (betlab.kalshi, betlab.fetch.kalshi).

Fixtures are real payloads fetched 2026-10-17 and trimmed: an ESPN college-football scoreboard
(TCU @ Baylor, Notre Dame @ BYU, San José St @ UTEP) with the matching Kalshi game / spread / total
markets, and the KXNFLTD ladders for CAR @ PHI (Oct 18) and WAS @ SF (Oct 19).  No network.
"""

import copy
import json
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from betlab import kalshi as K
from betlab import quietday
from betlab.cli import main
from betlab.fetch import FetchError
from betlab.fetch import kalshi as kf
from betlab.odds import (
    american_to_decimal,
    decimal_to_american,
    ev,
    format_american,
    min_price_for_ev,
    prob_to_american,
)
from betlab.profile import DEFAULTS

PROFILE = copy.deepcopy(DEFAULTS)          # min_ev: moneyline 2.5%, spread/total 2%, prop 4%
FIXTURES = Path(__file__).resolve().parent / "fixtures"
EXAMPLE = str(FIXTURES.parent.parent / "config" / "profile.example.json")   # not the local profile


@pytest.fixture
def sb(fixture_json):
    return fixture_json("espn_ncaaf_scoreboard_20261017.json")


@pytest.fixture
def mk(fixture_json):
    return fixture_json("kalshi_ncaaf_markets_20261017.json")["markets"]


@pytest.fixture
def td(fixture_json):
    return fixture_json("kalshi_nfl_td_20261018.json")["markets"]


def _rows(out, game, market=None):
    return {r["label"]: r for r in out["rows"] if r["game"] == game and (market is None or r["market"] == market)}


def _scan(sb, mk, **kw):
    return K.scan_games("ncaaf", sb, mk, PROFILE, now_iso="2026-10-17T18:06:00Z", **kw)


def _tight(price, p, bar, push=0.0, boost=0.0):
    """``price`` clears the EV bar at p (after a profit boost) and one cent worse does not."""
    def boosted_ev(a):
        return ev(p, 1 + (american_to_decimal(a) - 1) * (1 + boost), push)
    a = float(price)
    worse = -101.0 if a == 100 else a - 1
    return boosted_ev(a) >= bar - 1e-9 > boosted_ev(worse)       # exactly at the bar counts


def _set_ml(sb, short_name, home_odds=None, away_odds=None):
    ev_ = next(e for e in sb["events"] if e["shortName"] == short_name)
    ml = ev_["competitions"][0]["odds"][0]["moneyline"]
    if home_odds is not None:
        ml["home"]["close"]["odds"] = home_odds
    if away_odds is not None:
        ml["away"]["close"]["odds"] = away_odds


# ---------------------------------------------------------------------------
# quotes
# ---------------------------------------------------------------------------

def test_quote_reads_dollar_and_fp_fields(mk):
    m = next(m for m in mk["KXNCAAFGAME"] if m["ticker"] == "KXNCAAFGAME-26OCT16TCUBAY-BAY")
    q = K.quote(m)
    assert q["ticker"] == "KXNCAAFGAME-26OCT16TCUBAY-BAY" and q["event_ticker"] == "KXNCAAFGAME-26OCT16TCUBAY"
    assert q["sub_title"] == "Baylor" and q["strike"] is None and q["status"] == "active"
    assert (q["bid"], q["ask"], q["mid"], q["width"]) == (0.65, 0.66, 0.655, 0.01)
    assert q["volume"] == pytest.approx(16517.75) and q["volume_24h"] == pytest.approx(11551.23)
    assert q["open_interest"] == pytest.approx(16039.09)
    assert q["occurrence"] == "2026-10-17T03:00:00Z"
    t = K.quote(next(m for m in mk["KXNCAAFTOTAL"] if m["ticker"] == "KXNCAAFTOTAL-26OCT17TCUBAY-51"))
    assert t["strike"] == 50.5 and t["mid"] == pytest.approx(0.485)


@pytest.mark.parametrize("bid,ask", [("0.0000", "0.0100"), ("0.4000", "0.0000"), ("0.5500", "0.5000"),
                                     (None, "0.5000"), ("", "0.5"), ("abc", "0.5")])
def test_bad_quotes_have_no_mid(bid, ask):
    q = K.quote({"ticker": "X-1", "event_ticker": "X", "yes_bid_dollars": bid, "yes_ask_dollars": ask})
    assert q["mid"] is None and q["width"] is None
    assert q["volume"] == 0.0 and q["volume_24h"] is None


def test_quote_falls_back_to_expected_expiration_and_legacy_volume():
    q = K.quote({"ticker": "X-1", "event_ticker": "X", "yes_bid_dollars": "0.4", "yes_ask_dollars": "0.42",
                 "volume": 750, "expected_expiration_time": "2026-10-18T02:00:00Z"})
    assert q["volume"] == 750 and q["occurrence"] == "2026-10-18T02:00:00Z" and q["width"] == pytest.approx(0.02)


def test_liquidity_rule():
    assert K.liquid(0.02, 500)
    assert not K.liquid(0.03, 10_000)
    assert not K.liquid(0.01, 499.9)
    assert not K.liquid(0.01, 10_000, trading=False)
    assert not K.liquid(None, 10_000)
    assert K.liquid(0.03, 100, max_width=0.05, min_volume=50)


# ---------------------------------------------------------------------------
# names and dates
# ---------------------------------------------------------------------------

def test_norm_strips_accents_and_abbreviations():
    assert K.norm("San José St.") == K.norm("San Jose State") == K.norm("SAN JOSE ST") == "san jose state"
    assert K.norm("Texas A&M") == "texas a and m"
    assert K.norm("Hawai'i") == K.norm("Hawaiʻi") == K.norm("Hawaii") == "hawaii"
    assert K.norm("The University of Hawai'i") == "of hawaii"
    assert K.norm("Miami (OH)") == "miami oh"
    assert K.norm(None) == ""


def test_team_side():
    ku = {"location": "Kansas", "shortDisplayName": "Kansas", "displayName": "Kansas Jayhawks", "name": "Jayhawks",
          "abbreviation": "KU"}
    ksu = {"location": "Kansas State", "shortDisplayName": "Kansas St", "displayName": "Kansas State Wildcats",
           "name": "Wildcats", "abbreviation": "KSU"}
    assert K.team_side("Kansas", ksu, ku) == "away"            # exact beats 'kansas' inside 'kansas state'
    assert K.team_side("Kansas St.", ksu, ku) == "home"
    sjsu = {"location": "San José State", "shortDisplayName": "San José St", "displayName": "San José State Spartans",
            "name": "Spartans", "abbreviation": "SJSU"}
    utep = {"location": "UTEP", "shortDisplayName": "UTEP", "displayName": "UTEP Miners", "name": "Miners",
            "abbreviation": "UTEP"}
    assert K.team_side("San Jose St.", utep, sjsu) == "away"
    assert K.team_side("Nevada", utep, sjsu) is None
    lar = {"location": "Los Angeles", "displayName": "Los Angeles Rams", "name": "Rams", "abbreviation": "LAR"}
    lac = {"location": "Los Angeles", "displayName": "Los Angeles Chargers", "name": "Chargers", "abbreviation": "LAC"}
    assert K.team_side("Los Angeles R", lac, lar) == "away"
    assert K.team_side("Los Angeles C", lac, lar) == "home"
    assert K.team_side("Los Angeles", lac, lar) is None        # ambiguous: no side


def test_rules_teams_and_date_code():
    assert K.rules_teams("If the teams collectively score more than 31.5 points in the TCU vs Baylor college "
                         "football game originally scheduled for Oct 17, 2026, then ...") == ["TCU", "Baylor"]
    assert K.rules_teams("If UTEP wins the San Jose St. vs UTEP college football game originally scheduled for "
                         "Oct 17, 2026") == ["San Jose St.", "UTEP"]
    assert K.rules_teams("... in the Pittsburgh vs Utah NHL game originally scheduled for Oct 19") == ["Pittsburgh", "Utah"]
    assert K.rules_teams("... in the Carolina vs Philadelphia Pro Football game originally scheduled") == \
        ["Carolina", "Philadelphia"]
    assert K.rules_teams("no teams here") == []
    assert K.date_code("KXNCAAFGAME-26OCT16TCUBAY") == (date(2026, 10, 16), "TCUBAY")
    assert K.date_code("KXMLBGAME-26OCT172000TBCLE") == (date(2026, 10, 17), "TBCLE")
    assert K.date_code("KXNFLTD") == (None, "")
    assert K.date_code("KXNCAAFGAME-26XYZ16TCUBAY")[0] is None


def test_betting_day_runs_to_4am_eastern():
    assert K.betting_day("2026-10-20T03:15:00Z") == date(2026, 10, 19)      # MNF, 11:15 PM ET
    assert K.betting_day("2026-10-18T07:30:00Z") == date(2026, 10, 17)      # 3:30 AM ET counts as the night before
    assert K.betting_day("2026-10-18T20:00:00Z") == date(2026, 10, 18)
    assert K.betting_day(None) is None


# ---------------------------------------------------------------------------
# event matching
# ---------------------------------------------------------------------------

def test_matches_across_ticker_date_codes(sb, mk):
    """The TCU @ Baylor moneyline event carries 26OCT16 (and an occurrence 20 h early) for an Oct 17 game."""
    out = _scan(sb, mk)
    assert out["unmatched"] == [] and out["skipped_not_pregame"] == 0
    rows = _rows(out, "TCU @ Baylor")
    assert rows["Baylor ML"]["kalshi_event"] == "KXNCAAFGAME-26OCT16TCUBAY"
    assert rows["Baylor -4.5"]["kalshi_event"] == "KXNCAAFSPREAD-26OCT17TCUBAY"
    assert rows["Over 50.5"]["kalshi_event"] == "KXNCAAFTOTAL-26OCT17TCUBAY"
    # accented ESPN name vs 'San Jose St.' on Kalshi
    sj = _rows(out, "San José St @ UTEP")
    assert set(sj) == {"San José St ML", "UTEP ML", "San José St -7", "UTEP +7", "Over 45.5", "Under 45.5"}
    assert len(out["rows"]) == 18 and all(r["hours_to_start"] > 0 for r in out["rows"])


def _shift(markets, prefix, iso):
    for m in markets:
        if m["event_ticker"].startswith(prefix):
            m["occurrence_datetime"] = iso


def test_window_rejects_far_events_with_reason(sb, mk):
    mk = copy.deepcopy(mk)
    _shift(mk["KXNCAAFGAME"], "KXNCAAFGAME-26OCT16TCUBAY", "2026-10-19T11:00:00Z")      # kickoff + 36 h
    assert "Baylor ML" in _rows(_scan(sb, mk), "TCU @ Baylor")
    _shift(mk["KXNCAAFGAME"], "KXNCAAFGAME-26OCT16TCUBAY", "2026-10-19T12:00:00Z")      # kickoff + 37 h
    out = _scan(sb, mk)
    assert "Baylor ML" not in _rows(out, "TCU @ Baylor") and "Baylor -4.5" in _rows(out, "TCU @ Baylor")
    miss = [u for u in out["unmatched"] if u["game"] == "TCU @ Baylor"]
    assert miss == [{"game": "TCU @ Baylor", "start": "2026-10-17T23:00Z", "market": "moneyline",
                     "reason": "KXNCAAFGAME-26OCT16TCUBAY names both teams but occurs +37 h from kickoff "
                               "(window ±36 h)"}]
    assert "Baylor ML" in _rows(_scan(sb, mk, window_h=40), "TCU @ Baylor")


def test_unmatched_game_reports_reason(sb, mk):
    mk = {s: [m for m in ms if "SJSUUTEP" not in m["event_ticker"]] for s, ms in mk.items()}
    out = _scan(sb, mk)
    assert out["unmatched"] == [{"game": "San José St @ UTEP", "start": "2026-10-18T01:00Z", "market": "all",
                                 "reason": "no open Kalshi event names both teams"}]
    assert not _rows(out, "San José St @ UTEP")


def test_date_code_breaks_ties_then_time(sb, mk):
    """Two TCU-Baylor moneyline events inside the window: the one dated on the game's ET date wins."""
    mk = copy.deepcopy(mk)
    twin = []
    for m in mk["KXNCAAFGAME"]:
        if m["event_ticker"] == "KXNCAAFGAME-26OCT16TCUBAY":
            c = copy.deepcopy(m)
            c["event_ticker"] = "KXNCAAFGAME-26OCT17TCUBAY"
            c["ticker"] = c["ticker"].replace("26OCT16", "26OCT17")
            c["occurrence_datetime"] = "2026-10-19T05:00:00Z"                # +30 h; the real one is -20 h
            c["yes_bid_dollars"], c["yes_ask_dollars"] = ("0.6000", "0.6100") if c["yes_sub_title"] == "Baylor" \
                else ("0.4000", "0.4100")
            twin.append(c)
    mk["KXNCAAFGAME"] += twin
    rows = _rows(_scan(sb, mk), "TCU @ Baylor")
    assert rows["Baylor ML"]["kalshi_event"] == "KXNCAAFGAME-26OCT17TCUBAY"
    assert rows["Baylor ML"]["p_mid"] == pytest.approx(0.605 / (0.605 + 0.405), abs=1e-4)
    for c in twin:                       # both dated Oct 16: the start nearer kickoff wins (-23 h vs +27 h)
        c["event_ticker"] = c["event_ticker"].replace("26OCT17", "26OCT16X")
    rows = _rows(_scan(sb, mk), "TCU @ Baylor")
    assert rows["Baylor ML"]["kalshi_event"] == "KXNCAAFGAME-26OCT16TCUBAY"


def test_total_without_team_text_links_by_ticker_key(sb, mk):
    mk = copy.deepcopy(mk)
    for m in mk["KXNCAAFTOTAL"]:
        m.pop("rules_primary", None)
    rows = _rows(_scan(sb, mk), "TCU @ Baylor", "total")
    assert rows["Over 50.5"]["kalshi_event"] == "KXNCAAFTOTAL-26OCT17TCUBAY"


def test_ticker_key_of_espn_abbreviations_matches_when_names_differ(sb, mk):
    """Crafted from the real SJSU @ UTEP markets: rename San Jose St. to a name ESPN does not use
    (live case: Kalshi 'Louisiana-Monroe' vs ESPN 'UL Monroe', event key LTULM)."""
    mk = copy.deepcopy(mk)
    for ms in mk.values():
        for m in ms:
            for k in ("yes_sub_title", "rules_primary", "title"):
                if m.get(k):
                    m[k] = m[k].replace("San Jose St.", "SJ State")
    sjsu, utep = (next(e for e in sb["events"] if e["shortName"] == "SJSU @ UTEP")["competitions"][0]["competitors"][i]
                  ["team"] for i in (1, 0))
    assert K.team_side("SJ State", utep, sjsu) is None
    assert K.sides_by_name(["SJ State", "UTEP"], utep, sjsu) == {"SJ State": "away", "UTEP": "home"}
    assert K.sides_by_name(["UTEP", "UTEP Miners"], utep, sjsu) == {"UTEP": None, "UTEP Miners": None}
    out = _scan(sb, mk)
    assert out["unmatched"] == []
    rows = _rows(out, "San José St @ UTEP")
    assert rows == _rows(_scan(sb, K.flatten_markets(mk)), "San José St @ UTEP")
    assert len(rows) == 6 and rows["Over 45.5"]["kalshi_event"] == "KXNCAAFTOTAL-26OCT17SJSUUTEP"
    assert rows["San José St ML"]["p_mid"] == round(0.715 / (0.715 + 0.285), 4)
    assert rows["San José St -7"]["push"] == 0.07


def _ksu_okst(sb, mk):
    """TCU @ Baylor relabelled Kansas St @ Oklahoma St, with Kalshi's real event for it (dated Oct 16,
    occurrence -20 h, as the real TCU-BAY one) and a 'Kansas vs Oklahoma' event near kickoff."""
    sb, ev_ = copy.deepcopy(sb), None
    ev_ = next(e for e in sb["events"] if e["shortName"] == "TCU @ BAY")
    for c in ev_["competitions"][0]["competitors"]:
        c["team"].update({"location": "Oklahoma State", "shortDisplayName": "Oklahoma St", "name": "Cowboys",
                          "displayName": "Oklahoma State Cowboys", "abbreviation": "OKST"} if c["homeAway"] == "home"
                         else {"location": "Kansas State", "shortDisplayName": "Kansas St", "name": "Wildcats",
                               "displayName": "Kansas State Wildcats", "abbreviation": "KSU"})
    right, wrong = [], []
    for m in mk["KXNCAAFGAME"]:
        if "TCUBAY" not in m["event_ticker"]:
            continue
        r, w = copy.deepcopy(m), copy.deepcopy(m)
        for k in ("yes_sub_title", "rules_primary", "title"):
            if r.get(k):
                r[k] = r[k].replace("Baylor", "Oklahoma St.").replace("TCU", "Kansas St.")
                w[k] = w[k].replace("Baylor", "Oklahoma").replace("TCU", "Kansas")
        r["event_ticker"], r["ticker"] = (x.replace("TCUBAY", "KSUOKST") for x in (r["event_ticker"], r["ticker"]))
        w["event_ticker"], w["ticker"] = (x.replace("26OCT16TCUBAY", "26OCT17KUOU") for x in (m["event_ticker"], m["ticker"]))
        w["occurrence_datetime"] = "2026-10-18T02:30:00Z"
        w["yes_bid_dollars"], w["yes_ask_dollars"] = ("0.8000", "0.8100") if w["yes_sub_title"] == "Oklahoma" \
            else ("0.1900", "0.2000")
        right.append(r)
        wrong.append(w)
    return sb, right, wrong


def test_partial_names_need_an_espn_abbreviation_in_the_ticker(sb, mk):
    """'Kansas' and 'Oklahoma' sit inside 'Kansas State' and 'Oklahoma State', but KUOU is another game."""
    sb, right, wrong = _ksu_okst(sb, mk)
    out = K.scan_games("ncaaf", sb, {"KXNCAAFGAME": wrong}, PROFILE, now_iso="2026-10-17T18:06:00Z")
    assert not _rows(out, "Kansas St @ Oklahoma St")
    miss = next(u for u in out["unmatched"] if u["game"] == "Kansas St @ Oklahoma St")
    assert "KUOU names the teams only in part" in miss["reason"]
    out = K.scan_games("ncaaf", sb, {"KXNCAAFGAME": right + wrong}, PROFILE, now_iso="2026-10-17T18:06:00Z")
    rows = _rows(out, "Kansas St @ Oklahoma St")         # the exact names win over date code and time
    assert rows["Oklahoma St ML"]["kalshi_event"] == "KXNCAAFGAME-26OCT16KSUOKST"
    assert rows["Oklahoma St ML"]["p_mid"] == round(0.655 / (0.655 + 0.355), 4) and out["value"] == []
    # a partial name with ESPN's abbreviation in the ticker still matches ('Miami (FL)' in FSUMIA)
    home = {"location": "Miami", "shortDisplayName": "Miami", "displayName": "Miami Hurricanes", "abbreviation": "MIA"}
    away = {"location": "Florida State", "shortDisplayName": "Florida St", "abbreviation": "FSU"}
    game = {"home": home, "away": away, "kickoff": K._dt("2026-10-17T23:00Z"), "et_date": date(2026, 10, 17)}
    ev_ = {"event_ticker": "KXNCAAFGAME-26OCT17FSUMIA", "names": ["Florida St.", "Miami (FL)"], "key": "FSUMIA",
           "date_code": date(2026, 10, 17), "occurrence": K._dt("2026-10-18T02:00Z"), "start": None}
    assert K.match_event(game, [ev_])[0] is ev_
    assert K.match_event(game, [dict(ev_, key="FAUMIAOH")])[0] is None


def test_doubleheader_gets_one_event_per_game():
    """Kalshi's occurrence is the start + 3 h; MLB tickers carry the Eastern start time."""
    tb = {"location": "Tampa Bay", "shortDisplayName": "Rays", "displayName": "Tampa Bay Rays", "abbreviation": "TB"}
    cle = {"location": "Cleveland", "shortDisplayName": "Guardians", "displayName": "Cleveland Guardians",
           "abbreviation": "CLE"}

    def game(gid, start):
        odds = {"provider": {"name": "DraftKings"},
                "moneyline": {"home": {"close": {"odds": "-120"}}, "away": {"close": {"odds": "+100"}}}}
        return {"id": gid, "date": start, "status": {"type": {"state": "pre"}}, "competitions": [{
            "competitors": [{"homeAway": "home", "team": cle}, {"homeAway": "away", "team": tb}], "odds": [odds]}]}

    def markets(code, occurrence, p_cle):
        et = f"KXMLBGAME-{code}TBCLE"
        rules = "If {} wins the Tampa Bay vs Cleveland pro baseball game originally scheduled for Jul 4, 2026"
        return [{"ticker": f"{et}-{t}", "event_ticker": et, "yes_sub_title": sub, "status": "active",
                 "yes_bid_dollars": f"{p - 0.005:.4f}", "yes_ask_dollars": f"{p + 0.005:.4f}", "volume_fp": "9000",
                 "occurrence_datetime": occurrence, "rules_primary": rules.format(sub)}
                for t, sub, p in (("CLE", "Cleveland", p_cle), ("TB", "Tampa Bay", 1 - p_cle))]

    assert K.ticker_start("KXMLBGAME-26JUL041305TBCLE") == K._dt("2026-07-04T17:05Z")     # 1:05 PM EDT
    assert K.ticker_start("KXMLBGAME-26OCT152000MILLAD") == K._dt("2026-10-16T00:00Z")
    assert K.ticker_start("KXNCAAFGAME-26OCT16TCUBAY") is None
    sb = {"events": [game("1", "2026-07-04T17:05Z"), game("2", "2026-07-04T22:35Z")]}
    ms = markets("26JUL041305", "2026-07-04T20:05:00Z", 0.40) + markets("26JUL041835", "2026-07-05T01:35:00Z", 0.60)
    out = K.scan_games("mlb", sb, ms, PROFILE, now_iso="2026-07-04T15:00:00Z")
    got = {(r["start"], r["label"]): (r["kalshi_event"], r["p_mid"]) for r in out["rows"]}
    assert got[("2026-07-04T17:05Z", "Guardians ML")] == ("KXMLBGAME-26JUL041305TBCLE", 0.4)
    assert got[("2026-07-04T22:35Z", "Guardians ML")] == ("KXMLBGAME-26JUL041835TBCLE", 0.6)
    # with game 2's event missing, game 1's event is not reused for it
    out = K.scan_games("mlb", sb, markets("26JUL041305", "2026-07-04T20:05:00Z", 0.40), PROFILE)
    assert {r["start"] for r in out["rows"]} == {"2026-07-04T17:05Z"}
    assert [(u["market"], u["reason"]) for u in out["unmatched"] if u["start"] == "2026-07-04T22:35Z"] == \
        [("all", "KXMLBGAME-26JUL041305TBCLE fits Rays @ Guardians (2026-07-04T17:05Z) better")]


def test_only_pregame_and_priced_games(sb, mk):
    sb = copy.deepcopy(sb)
    sb["events"][0]["status"]["type"]["state"] = "in"
    sb["events"][1]["competitions"][0]["odds"] = []
    out = _scan(sb, mk)
    assert out["skipped_not_pregame"] == 1
    assert {u["game"]: u["reason"] for u in out["unmatched"]} == {"Notre Dame @ BYU": "no DraftKings prices on ESPN"}
    assert {r["game"] for r in out["rows"]} == {"San José St @ UTEP"}


# ---------------------------------------------------------------------------
# fair prices
# ---------------------------------------------------------------------------

def test_moneyline_normalised_with_band(sb, mk):
    rows = _rows(_scan(sb, mk), "TCU @ Baylor", "moneyline")
    bay, tcu = rows["Baylor ML"], rows["TCU ML"]
    p = 0.655 / (0.655 + 0.355)
    lo, hi = 0.65 / (0.65 + 0.36), 0.66 / (0.66 + 0.35)
    assert bay["p_mid"] == round(p, 4) and bay["p_low"] == round(lo, 4) and bay["p_high"] == round(hi, 4)
    assert tcu["p_mid"] == round(1 - p, 4) and tcu["p_low"] == round(1 - hi, 4) and tcu["p_high"] == round(1 - lo, 4)
    assert bay["price"] == "-205" and tcu["price"] == "+170"
    assert bay["ev_mid"] == round(ev(p, american_to_decimal(-205)), 4)
    assert bay["ev_low"] == round(ev(lo, american_to_decimal(-205)), 4)
    assert tcu["ev_low"] == round(ev(1 - hi, american_to_decimal(170)), 4)
    assert bay["fair"] == format_american(prob_to_american(p))
    assert bay["width"] == 0.01 and bay["volume"] == 12411                       # min of the two sides
    f = K.moneyline_fair({"mid": None}, {"mid": 0.5})
    assert f is None


def test_ladder_exact_interpolated_and_gap():
    def q(b, a, v=1000.0):
        return {"bid": b, "ask": a, "mid": (a + b) / 2, "width": round(a - b, 6), "volume": v, "status": "active"}

    ladder = {44.5: q(0.58, 0.59, 6915.7), 47.5: q(0.49, 0.50, 78907.2), 52.5: q(0.30, 0.33, 200.0)}
    x = K.ladder_point(ladder, 47.5)
    assert x["exact"] and x["p"] == pytest.approx(0.495) and x["strikes"] == [47.5]
    i = K.ladder_point(ladder, 46.5)                          # 2/3 of the way from 44.5 to 47.5
    assert not i["exact"] and i["strikes"] == [44.5, 47.5]
    assert i["p"] == pytest.approx(0.585 + (0.495 - 0.585) * 2 / 3)
    assert i["bid"] == pytest.approx(0.58 + (0.49 - 0.58) * 2 / 3) and i["ask"] == pytest.approx(0.59 + (0.50 - 0.59) * 2 / 3)
    assert i["volume"] == 6915.7 and i["width"] == 0.01
    w = K.ladder_point(ladder, 50.5, gap=5)                   # smaller volume, larger width of the neighbours
    assert w["volume"] == 200.0 and w["width"] == 0.03
    assert K.ladder_point(ladder, 50.5, gap=3) is None        # neighbours 5 apart
    assert K.ladder_point(ladder, 46.5, gap=0) is None        # exact only (NFL spreads)
    assert K.ladder_point(ladder, 40.5) is None and K.ladder_point(ladder, 60.5) is None


def test_line_fair_push_and_sides():
    def q(b, a):
        return {"bid": b, "ask": a, "mid": (a + b) / 2, "width": round(a - b, 6), "volume": 900.0, "status": "active"}

    ladder = {6.5: q(0.53, 0.54), 7.5: q(0.46, 0.47)}
    f = K.line_fair(ladder, 7)
    push = 0.535 - 0.465
    assert f["over"]["push"] == pytest.approx(push) == f["under"]["push"]
    assert f["over"]["p_mid"] == pytest.approx(0.465) and f["over"]["p_low"] == 0.46
    assert f["under"]["p_mid"] == pytest.approx(0.465) and f["under"]["p_low"] == pytest.approx(1 - 0.54)
    assert f["over"]["p_mid"] + f["under"]["p_mid"] + push == pytest.approx(1.0)
    assert f["over"]["strikes"] == [6.5, 7.5] and f["over"]["exact"]
    h = K.line_fair(ladder, 7.5)
    assert h["over"]["push"] == 0 and h["under"]["p_mid"] == pytest.approx(0.535) and h["under"]["p_high"] == 0.54
    assert K.line_fair(ladder, 8) is None                     # 8.5 missing


def test_scan_rows_exact_interpolated_and_push(sb, mk):
    out = _scan(sb, mk)
    nd = _rows(out, "Notre Dame @ BYU")
    over = nd["Over 46.5"]                                    # Kalshi strikes 44.5 and 47.5 only
    assert not over["exact"] and over["strikes"] == [44.5, 47.5]
    assert over["p_mid"] == round(0.585 + (0.495 - 0.585) * 2 / 3, 4) and over["volume"] == 6916
    assert nd["Notre Dame -10.5"]["exact"] and nd["Notre Dame -10.5"]["p_mid"] == 0.505
    assert nd["BYU +10.5"]["p_mid"] == 0.495
    sj = _rows(out, "San José St @ UTEP")
    fav, dog = sj["San José St -7"], sj["UTEP +7"]            # whole number: push = P(over 6.5) - P(over 7.5)
    assert fav["push"] == dog["push"] == 0.07 and fav["strikes"] == [6.5, 7.5]
    assert fav["p_mid"] == 0.465 and dog["p_mid"] == 0.465
    assert fav["ev_mid"] == round(ev(0.465, american_to_decimal(-108), 0.07), 4)
    assert fav["volume"] == 6880                              # smaller of the two strikes
    assert _tight(fav["bet_only_at"], 0.46, 0.02, 0.07) and fav["bet_only_at"] == "+107"
    assert all(_tight(r["bet_only_at"], r["p_low"], r["min_ev"], r["push"]) for r in out["rows"]
               if abs(r["p_low"] * 1e4 - round(r["p_low"] * 1e4)) < 1e-9)


def test_scan_rows_name_the_markets_their_closing_price_comes_from(sb, mk):
    """Each row on an exact strike names the Kalshi market whose last trade before the start is its final
    fair price: the side's own market, ``:no`` for the other side of a strike, and for a whole-number
    line the two strikes around it (the push sits between them).  A moneyline also names the other team's
    market, because its fair chance is the two normalised.  A line between strikes has none."""
    out = _scan(sb, mk)
    tcu = _rows(out, "TCU @ Baylor")
    home, away = "KXNCAAFGAME-26OCT16TCUBAY-BAY", "KXNCAAFGAME-26OCT16TCUBAY-TCU"
    assert tcu["TCU ML"]["close"] == {"win": away, "push": None, "other": home}
    assert tcu["Baylor ML"]["close"] == {"win": home, "push": None, "other": away}
    assert tcu["Baylor -4.5"]["close"] == {"win": "KXNCAAFSPREAD-26OCT17TCUBAY-BAY5", "push": None, "other": None}
    assert tcu["TCU +4.5"]["close"] == {"win": "KXNCAAFSPREAD-26OCT17TCUBAY-BAY5:no", "push": None, "other": None}
    assert tcu["Over 50.5"]["close"] == {"win": "KXNCAAFTOTAL-26OCT17TCUBAY-51", "push": None, "other": None}
    assert tcu["Under 50.5"]["close"] == {"win": "KXNCAAFTOTAL-26OCT17TCUBAY-51:no", "push": None, "other": None}
    sj = _rows(out, "San José St @ UTEP")                     # -7 wins by over 7.5 and pushes between 6.5 and 7.5
    pair = ["KXNCAAFSPREAD-26OCT17SJSUUTEP-SJSU7", "KXNCAAFSPREAD-26OCT17SJSUUTEP-SJSU8"]
    assert sj["San José St -7"]["close"] == {"win": pair[1], "push": pair, "other": None}
    assert sj["UTEP +7"]["close"] == {"win": pair[0] + ":no", "push": pair, "other": None}
    nd = _rows(out, "Notre Dame @ BYU")
    assert nd["Over 46.5"]["close"] is None and nd["Under 46.5"]["close"] is None    # between 44.5 and 47.5


def test_scan_rows_carry_the_espn_event_id(sb, mk):
    """The game's ESPN id stays the same when its start time is corrected, so it is what tells one game
    from another over time (the label and the start do not)."""
    out = _scan(sb, mk)
    assert {r["game"]: r["event_id"] for r in out["rows"]} == {
        "TCU @ Baylor": "401856832", "Notre Dame @ BYU": "401856809", "San José St @ UTEP": "401864523"}


def test_unpriceable_lines_are_reported(sb, mk):
    mk = copy.deepcopy(mk)
    mk["KXNCAAFTOTAL"] = [m for m in mk["KXNCAAFTOTAL"] if m["ticker"] != "KXNCAAFTOTAL-26OCT17NDBYU-45"]
    for m in mk["KXNCAAFGAME"]:
        if m["ticker"] == "KXNCAAFGAME-26OCT17SJSUUTEP-UTEP":
            m["yes_bid_dollars"] = "0.0000"
    out = _scan(sb, mk)
    assert {(u["game"], u["market"], u["reason"]) for u in out["unmatched"]} == {
        ("Notre Dame @ BYU", "total", "no Kalshi strike for 46.5 (gap 3)"),        # 41.5 to 47.5 is too wide
        ("San José St @ UTEP", "moneyline", "Kalshi quote missing or one-sided")}
    assert "Notre Dame ML" in _rows(out, "Notre Dame @ BYU") and "UTEP +7" in _rows(out, "San José St @ UTEP")


def test_football_spreads_exact_only():
    """Margins pile up on 3 and 7 in college too: the fixture's Baylor ladder has P(over 2.5) .61 and
    P(over 3.5) .535, 7.5% on a margin of exactly 3, which a straight line from 2.5 to 4.5 misses."""
    assert K.LEAGUES["nfl"]["gap_spread"] == 0 and K.LEAGUES["nfl"]["gap_total"] == 1
    assert K.LEAGUES["ncaaf"]["gap_spread"] == 0 and K.LEAGUES["ncaaf"].get("gap_total", K.GAP) == 3


def test_interpolated_points_are_never_value(sb, mk):
    sb, mk = copy.deepcopy(sb), copy.deepcopy(mk)
    mk["KXNCAAFSPREAD"] = [m for m in mk["KXNCAAFSPREAD"]
                           if m["ticker"] not in ("KXNCAAFSPREAD-26OCT17TCUBAY-BAY4", "KXNCAAFSPREAD-26OCT17TCUBAY-BAY5")]
    out = _scan(sb, mk)
    assert ("TCU @ Baylor", "spread", "no Kalshi strike for Baylor by 4.5 (gap 0)") in \
        {(u["game"], u["market"], u["reason"]) for u in out["unmatched"]}
    ev_ = next(e for e in sb["events"] if e["shortName"] == "ND @ BYU")
    ev_["competitions"][0]["odds"][0]["total"]["over"]["close"]["odds"] = "+110"
    over = _rows(_scan(sb, mk), "Notre Dame @ BYU")["Over 46.5"]         # between strikes 44.5 and 47.5
    assert not over["exact"] and over["liquid"] and over["ev_low"] > over["min_ev"] and not over["value"]


# ---------------------------------------------------------------------------
# liquidity and value
# ---------------------------------------------------------------------------

def test_no_value_on_real_slate(sb, mk):
    out = _scan(sb, mk)
    assert out["value"] == [] and all(r["liquid"] for r in out["rows"])
    assert all(r["ev_low"] <= r["ev_mid"] for r in out["rows"])
    assert [r["ev_low"] for r in out["rows"]] == sorted((r["ev_low"] for r in out["rows"]), reverse=True)


@pytest.mark.parametrize("price,value", [("+200", True), ("+193", False), ("+185", False)])
def test_value_needs_ev_low_over_bar(sb, mk, price, value):
    sb = copy.deepcopy(sb)
    _set_ml(sb, "TCU @ BAY", away_odds=price)
    tcu = _rows(_scan(sb, mk), "TCU @ Baylor")["TCU ML"]
    d = american_to_decimal(float(price))
    assert tcu["ev_mid"] == pytest.approx(ev(tcu["p_mid"], d), abs=2e-4) and tcu["min_ev"] == 0.025
    assert tcu["value"] is value
    if price == "+193":                                       # clears the bar at the mid, not at the bid
        assert tcu["ev_mid"] >= 0.025 > tcu["ev_low"]


def test_a_price_far_from_the_books_own_is_suspect_not_value(sb, mk):
    """The exchange and DraftKings' own no-vig price were within 5 points on all 3,972 liquid, exact rows
    scanned Nov 2 - Dec 1, 2026 (99% within 2.9).  A wider gap means the wrong game, team or line, or
    news one side has not priced: flagged, never a value bet."""
    base = _scan(sb, mk)["rows"]
    assert all(r["suspect"] is False and abs(r["gap"]) < 0.02 for r in base)
    tcu0 = next(r for r in base if r["label"] == "TCU ML")
    assert tcu0["book_p"] == pytest.approx(0.3553, abs=1e-4) and tcu0["gap"] == pytest.approx(-0.0038, abs=1e-4)
    sb = copy.deepcopy(sb)
    _set_ml(sb, "TCU @ BAY", away_odds="+300", home_odds="-400")       # the book now says 23.8%; the exchange 35%
    out = _scan(sb, mk)
    tcu = _rows(out, "TCU @ Baylor")["TCU ML"]
    assert tcu["liquid"] and tcu["exact"] and tcu["ev_low"] > tcu["min_ev"]
    assert tcu["book_p"] == pytest.approx(0.2381, abs=1e-4) and tcu["gap"] == pytest.approx(0.1134, abs=1e-4)
    assert tcu["suspect"] is True and tcu["value"] is False and out["value"] == []
    assert K.candidates([tcu])[0]["suspect"] is True


def test_illiquid_never_value(sb, mk):
    sb, mk = copy.deepcopy(sb), copy.deepcopy(mk)
    _set_ml(sb, "TCU @ BAY", away_odds="+215")       # +250 would sit over 5 points from the book: suspect
    for m in mk["KXNCAAFGAME"]:
        if m["ticker"] == "KXNCAAFGAME-26OCT16TCUBAY-TCU":
            m["volume_fp"] = "120.00"
    out = _scan(sb, mk)
    tcu = _rows(out, "TCU @ Baylor")["TCU ML"]
    assert tcu["ev_low"] > 0.05 and tcu["volume"] == 120 and not tcu["liquid"] and not tcu["value"]
    assert not tcu["suspect"]
    assert out["value"] == []
    out = _scan(sb, mk, min_volume=100)
    assert _rows(out, "TCU @ Baylor")["TCU ML"]["value"] and len(out["value"]) == 1


def test_rows_work_as_quietday_candidates(sb, mk):
    cands = K.candidates(_scan(sb, mk)["rows"], sport="NCAAF")
    assert cands[0]["p_win"] == 0.785 and cands[0]["price"] == "-395"
    prof = copy.deepcopy(PROFILE)
    prof["quiet_day_pick"]["enabled"] = True
    res = quietday.pick(cands, prof, bankroll=176.0)
    assert res["status"] == "pick" and res["pick"]["label"] == "Notre Dame ML"


def test_candidates_carry_the_cautious_end_of_the_price(sb, mk):
    """quietday judges 'value' at the bid end, so a candidate priced at the mid keeps its p_low."""
    rows = _scan(sb, mk)["rows"]
    c = K.candidates(rows, sport="NCAAF")[0]
    assert c["p_low"] == rows[0]["p_low"] and c["p_low"] <= c["p_win"] == rows[0]["p_mid"]
    assert K.candidates(rows, sport="NCAAF", conservative=True)[0]["p_win"] == rows[0]["p_low"]


def test_lines_doc_keeps_every_scanned_line_for_the_standing_record(sb, mk):
    """Every line of the day, not only the picks: the morning price against the exchange now, the book's
    own closing line filled in later.  A line seen in two scans is kept once, as first seen."""
    out = _scan(sb, mk)
    doc = K.lines_doc([out, out], "2026-10-17")
    assert doc["date"] == "2026-10-17" and doc["n"] == 18 == len(doc["rows"])
    tcu = next(r for r in doc["rows"] if r["label"] == "TCU ML")
    assert tcu == {"lg": "ncaaf", "game": "TCU @ Baylor", "start": "2026-10-17T23:00Z", "market": "moneyline",
                   "side": "away", "label": "TCU ML", "line": None, "price": "+170", "p_mid": 0.3515, "p_low": 0.3465,
                   "ev_mid": -0.051, "liquid": True, "exact": True, "suspect": False, "hrs": 4.9, "gap": -0.0038,
                   "close": None, "moved": None, "res": None}


def test_cli_kalshi_lines(capsys, tmp_path):
    code, scan = _scan_cli(capsys, "--all")
    f = tmp_path / "scan.json"
    f.write_text(json.dumps(scan))
    code, doc = _cli(capsys, "kalshi", "lines", "--scans", str(f), "--date", "2026-10-17")
    assert code == 0 and doc["n"] == 18 and doc["rows"][0]["lg"] == "ncaaf" and "source" in doc


# ---------------------------------------------------------------------------
# anytime-TD board
# ---------------------------------------------------------------------------

def test_td_rung_encoding(td):
    rungs = {m["ticker"]: K.td_rung(m) for m in td}
    assert rungs["KXNFLTD-26OCT18CARPHI-CARCHUBBARD30-1"] == 1
    assert rungs["KXNFLTD-26OCT18CARPHI-CARCHUBBARD30-2"] == 2
    assert rungs["KXNFLTD-26OCT18CARPHI-CARCHUBBARD30-3"] == 3
    assert K.td_rung({"floor_strike": 0.5}) == 1 and K.td_rung({"ticker": "KXNFLTD-X-Y-2"}) == 2
    assert all(K.td_rung(m) == round(m["floor_strike"] + 0.5) for m in td)


def test_td_board_numbers(td):
    board = K.td_board(K.td_markets_on(td, "20261018"), PROFILE)
    rows = board["rows"]
    assert board["min_ev"] == 0.04 and len(rows) == 23                   # CAR @ PHI 1+ rungs only
    assert {r["game"] for r in rows} == {"Carolina vs Philadelphia"}
    assert [r["p_mid"] for r in rows] == sorted((r["p_mid"] for r in rows), reverse=True)
    hub = rows[0]
    assert (hub["player"], hub["team"], hub["p_mid"], hub["p_low"], hub["width"], hub["volume"]) == \
        ("Chuba Hubbard", "CAR", 0.495, 0.49, 0.01, 8618)
    assert hub["liquid"] and hub["fair"] == format_american(prob_to_american(0.495)) == "+102"
    d_min = min_price_for_ev(0.49, 0.04)                                 # 1.04 / 0.49 = 2.1224 (+112.2)
    assert decimal_to_american(d_min) == pytest.approx(112.245, abs=1e-3)
    assert hub["bet_only_at"] == "+113" and _tight("+113", 0.49, 0.04)  # rounded toward the better price
    # 50% boost: D = 1 + (d - 1) * 1.5 must reach 2.1224, so d >= 1 + 1.1224 / 1.5 = 1.7483 (-133.6)
    assert decimal_to_american(1 + (d_min - 1) / 1.5) == pytest.approx(-133.6, abs=0.05)
    assert hub["boosted"]["50%"] == "-133" and _tight("-133", 0.49, 0.04, boost=0.5)
    assert hub["boosted"]["25%"] == "-111" and _tight("-111", 0.49, 0.04, boost=0.25)
    by = {r["player"]: r for r in rows}
    assert not by["Jalen Hurts"]["liquid"] and by["Jalen Hurts"]["status"] == "inactive"
    assert not by["DeVonta Smith"]["liquid"] and by["DeVonta Smith"]["volume"] == 332
    assert by["PHI Eagles D/ST"]["team"] == "PHI" and by["Dameon Pierce"]["team"] == "PHI"


def test_td_board_date_filter_and_boost_keys(td):
    sun = K.td_markets_on(td, "20261018")
    mon = K.td_markets_on(td, "2026-10-19")                             # MNF occurs 03:15 UTC Tuesday
    assert {m["event_ticker"] for m in sun} == {"KXNFLTD-26OCT18CARPHI"}
    assert {m["event_ticker"] for m in mon} == {"KXNFLTD-26OCT19WASSF"}
    board = K.td_board(mon, PROFILE, boosts=(0.3, 1.0))
    top = board["rows"][0]
    assert top["player"] == "Christian McCaffrey" and top["team"] == "SF" and set(top["boosted"]) == {"30%", "100%"}
    assert top["bet_only_at"] == "-205" and _tight("-205", 0.70, 0.04)   # 1.04 / 0.70 = 1.4857 (-205.9)
    # -267 and -411 would clear the bar, but a DK/FD token needs -200 or longer
    assert top["boosted"] == {"30%": "-200", "100%": "-200"} and "-200" in board["rules"]["boosted"]
    free = K.td_board(mon, PROFILE, boosts=(0.3, 1.0), min_price=None)["rows"][0]
    assert free["boosted"] == {"30%": "-267", "100%": "-411"}
    assert _tight(free["boosted"]["100%"], 0.70, 0.04, boost=1.0) and _tight(free["boosted"]["30%"], 0.70, 0.04, boost=0.3)
    assert all(_tight(r["bet_only_at"], r["p_low"], 0.04) for r in board["rows"])


@pytest.mark.parametrize("key,code,name,team", [
    ("DALGB", "DALGPICKENS3", "George Pickens", "DAL"), ("NONYG", "NONFANT87", "Noah Fant", "NO"),
    ("NONYG", "NONODST", "NO Saints D/ST", "NO"), ("HOUJAC", "HOUJNOEL13", "Jaylin Noel", "HOU"),
    ("LACKC", "LACKMITCHELL34", "Keaton Mitchell", "LAC"), ("LACKC", "LACKVIDAL28", "Kimani Vidal", "LAC"),
    ("NYJNE", "NYJNYJDST", "NYJ Jets D/ST", "NYJ"), ("WASSF", "SFSFDST", "SF 49ers D/ST", "SF"),
    ("CARPHI", "CARRDOWDLE5", "Rico Dowdle", "CAR"), ("BUFLV", "LVAJEANTY2", "Ashton Jeanty", "LV")])
def test_td_team_from_the_player_code(key, code, name, team):
    m = {"event_ticker": f"KXNFLTD-26OCT18{key}", "ticker": f"KXNFLTD-26OCT18{key}-{code}-1",
         "yes_sub_title": f"{name}: 1+"}
    assert K._td_team(m) == team


def test_td_board_skips_bad_quotes():
    ms = [{"ticker": "KXNFLTD-26OCT18AB-AXX1-1", "event_ticker": "KXNFLTD-26OCT18AB", "yes_sub_title": "A X: 1+",
           "floor_strike": 0.5, "yes_bid_dollars": "0.0000", "yes_ask_dollars": "0.0100", "status": "active"}]
    board = K.td_board(ms, PROFILE)
    assert board["rows"] == [] and board["skipped_no_quote"] == 1


# ---------------------------------------------------------------------------
# fetch: pacing, retries, pagination (no network)
# ---------------------------------------------------------------------------

class Clock:
    def __init__(self):
        self.t = 1000.0
        self.sleeps = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(round(s, 6))
        self.t += s


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(kf, "_now", c.now)
    monkeypatch.setitem(kf._clock, "last", None)
    return c


def test_get_paces_calls(clock):
    calls = []

    def fetch(url, timeout=None, headers=None):
        calls.append(url)
        clock.t += 0.3                                      # the request itself takes 0.3 s
        return {"ok": len(calls)}, {}

    assert kf.get("/markets", fetch, clock.sleep, {"series_ticker": "KXNFLTD", "cursor": ""})["ok"] == 1
    assert clock.sleeps == []                                # first call: no wait
    kf.get("/markets", fetch, clock.sleep)
    assert clock.sleeps == [pytest.approx(kf.MIN_INTERVAL - 0.3)]
    clock.t += 5
    kf.get("/events", fetch, clock.sleep)
    assert len(clock.sleeps) == 1                            # already more than MIN_INTERVAL apart
    assert calls[0] == kf.BASE + "/markets?series_ticker=KXNFLTD"
    assert kf.MIN_INTERVAL >= 1.5


def test_get_backs_off_on_429_and_5xx(clock):
    answers = [FetchError("HTTP 429 for x"), FetchError("HTTP 503 for x"), {"markets": []}]

    def fetch(url, timeout=None, headers=None):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a, {}

    assert kf.get("/markets", fetch, clock.sleep) == {"markets": []}
    backoffs = [s for s in clock.sleeps if s >= kf.BACKOFF]
    assert backoffs[0] >= kf.RATE_LIMIT_WAIT and backoffs[1] >= kf.BACKOFF * 2


def test_get_gives_up_and_does_not_retry_4xx(clock):
    n = {"calls": 0}

    def busy(url, timeout=None, headers=None):
        n["calls"] += 1
        raise FetchError("HTTP 500 for x")

    with pytest.raises(FetchError):
        kf.get("/markets", busy, clock.sleep)
    assert n["calls"] == kf.RETRIES + 1
    n["calls"] = 0

    def missing(url, timeout=None, headers=None):
        n["calls"] += 1
        raise FetchError("HTTP 404 for x")

    with pytest.raises(FetchError):
        kf.get("/markets", missing, clock.sleep)
    assert n["calls"] == 1


def test_markets_and_events_follow_cursor(clock):
    seen = []

    def fetch(url, timeout=None, headers=None):
        q = parse_qs(urlparse(url).query)
        seen.append(q)
        page = q.get("cursor", [""])[0]
        key = "markets" if "/markets" in url else "events"
        nxt = {"": "c1", "c1": "c2", "c2": ""}[page]
        return {key: [{"ticker": f"T-{page or 'c0'}"}], "cursor": nxt}, {}

    ms = kf.markets(series="KXNFLTD", fetch=fetch, sleep=clock.sleep)
    assert [m["ticker"] for m in ms] == ["T-c0", "T-c1", "T-c2"]
    assert seen[0] == {"series_ticker": ["KXNFLTD"], "status": ["open"], "limit": ["1000"]}
    assert seen[2]["cursor"] == ["c2"]
    evs = kf.events("KXNFLTD", fetch=fetch, sleep=clock.sleep, nested=True)
    assert len(evs) == 3 and seen[3]["with_nested_markets"] == ["true"] and seen[3]["limit"] == ["200"]


def test_scan_fetches_without_date_filter(clock, sb, mk):
    urls = []

    def fetch(url, timeout=None, headers=None):
        urls.append(url)
        if "espn.com" in url:
            return copy.deepcopy(sb), {}
        q = parse_qs(urlparse(url).query)
        series = q["series_ticker"][0]
        return {"markets": copy.deepcopy(mk[series]), "cursor": ""}, {}

    out = K.scan("ncaaf", "20261017", PROFILE, fetch=fetch, sleep=clock.sleep, now_iso="2026-10-17T18:06:00Z")
    assert urls[0].endswith("/college-football/scoreboard?dates=20261017&groups=80&limit=300")
    kal = [parse_qs(urlparse(u).query) for u in urls[1:]]
    assert [q["series_ticker"][0] for q in kal] == ["KXNCAAFGAME", "KXNCAAFSPREAD", "KXNCAAFTOTAL"]
    assert all(q["status"] == ["open"] and "event_ticker" not in q for q in kal)
    assert out["rows"] == _scan(sb, mk)["rows"] and out["sources"]["kalshi_markets"] == sum(map(len, mk.values()))


def test_td_board_live_filters_by_date(clock, td):
    def fetch(url, timeout=None, headers=None):
        assert parse_qs(urlparse(url).query)["series_ticker"] == ["KXNFLTD"]
        return {"markets": copy.deepcopy(td), "cursor": ""}, {}

    board = K.td_board_live("20261019", PROFILE, fetch=fetch, sleep=clock.sleep)
    assert board["kalshi_markets"] == len(td) and {r["game"] for r in board["rows"]} == {"Washington vs San Francisco"}


def test_flatten_markets_shapes(mk, td):
    flat = K.flatten_markets(mk)
    assert len(flat) == sum(map(len, mk.values()))
    assert K.flatten_markets({"_fixture": "x", "markets": td}) == td
    assert K.flatten_markets({"events": [{"event_ticker": "E", "markets": td[:2]}]}) == td[:2]
    assert K.flatten_markets("nope") == []
    with pytest.raises(KeyError):
        K.scan_games("xfl", {}, [], PROFILE)


# ---------------------------------------------------------------------------
# CLI (offline: saved ESPN and Kalshi JSON)
# ---------------------------------------------------------------------------

def _cli(capsys, *argv):
    code = main([*argv, "--profile", EXAMPLE])
    return code, json.loads(capsys.readouterr().out)


def _scan_cli(capsys, *extra):
    return _cli(capsys, "kalshi", "scan", "--league", "ncaaf", "--now", "2026-10-17T18:06:00Z",
                "--scoreboard-json", str(FIXTURES / "espn_ncaaf_scoreboard_20261017.json"),
                "--markets-json", str(FIXTURES / "kalshi_ncaaf_markets_20261017.json"), *extra)


def test_cli_td_board_offline(capsys):
    td_file = str(FIXTURES / "kalshi_nfl_td_20261018.json")
    code, out = _cli(capsys, "kalshi", "td", "--date", "20261018", "--markets-json", td_file, "--boost", "25%", "50")
    assert code == 0 and out["rows_total"] == 23 and out["boosts"] == [0.25, 0.5] and out["date"] == "20261018"
    assert out["rows"] and all(r["liquid"] for r in out["rows"]) and len(out["rows"]) < 23
    hub = out["rows"][0]
    assert hub["player"] == "Chuba Hubbard" and hub["bet_only_at"] == "+113"
    assert hub["boosted"] == {"25%": "-111", "50%": "-133"}
    code, every = _cli(capsys, "kalshi", "td", "--date", "20261018", "--markets-json", td_file, "--all")
    assert code == 0 and len(every["rows"]) == 23 and "rows_total" not in every
    # the token's minimum odds in decimal, as boost takes it: 1.5 is -200
    code, dec = _cli(capsys, "kalshi", "td", "--date", "20261018", "--markets-json", td_file, "--min-price", "1.5")
    assert code == 0 and dec["rows"] == out["rows"] and "never shorter than -200" in dec["rules"]["boosted"]


def test_cli_scan_offline(capsys):
    code, out = _scan_cli(capsys, "--top", "3")
    assert code == 0 and out["league"] == "ncaaf" and out["rows_total"] == 18 and len(out["rows"]) == 3
    assert out["value"] == [] and out["unmatched"] == []                 # DraftKings' margin: no value
    assert out["rows"][0]["label"] == "Notre Dame ML" and out["rows"][0]["hours_to_start"] == 5.4
    code, every = _scan_cli(capsys, "--top", "0")                         # 0 = all, as in boost
    assert code == 0 and len(every["rows"]) == every["rows_total"] == 18


def test_cli_scan_output_feeds_boost(capsys, tmp_path):
    code, scan = _scan_cli(capsys, "--all")
    f = tmp_path / "scan.json"
    f.write_text(json.dumps(scan))
    empty = str(tmp_path / "bets.jsonl")                       # not the local ledger
    code, out = _cli(capsys, "boost", "--json", str(f), "--boost", "50%", "--bankroll", "175.98", "--top", "0",
                     "--ledger", empty)
    best = out["best"]
    assert code == 0 and best["label"] == "TCU +4.5" and best["boosted_american"] == "+136"
    assert best["stake"] == 5.0 and best["sport"] == "ncaaf"
    # judged at the bid end of the band (p_low), as the scan's value rule and the TD board are
    assert best["p_win"] == 0.5 and best["p_mid"] == 0.505 and best["fair_source"].startswith("Kalshi bid side")
    assert best["skip_if_base_worse_than"] == "-144"                                  # -147 at the mid
    # the scan's own rule: a line between two strikes gets a fair price, never a bet (Over/Under 46.5)
    interp = "line between two Kalshi strikes (interpolated)"
    assert out["filtered_out"] == {interp: 2}
    assert not any(r["label"].endswith("46.5") for k in ("ranked", "below_bar", "ineligible") for r in out[k])
    assert len(out["ranked"]) + len(out["below_bar"]) + len(out["ineligible"]) == 16
    assert {r["label"] for r in out["ineligible"]} == {"Notre Dame ML", "San José St ML", "Baylor ML"}  # < -200
    # the token covers one game: the best use is on that game, whatever pays more elsewhere
    code, one = _cli(capsys, "boost", "--json", str(f), "--boost", "50%", "--bankroll", "175.98", "--ledger", empty,
                     "--game", "Baylor vs TCU")                                  # either order, 'vs' or '@'
    assert one["best"]["game"] == "TCU @ Baylor"
    assert one["filtered_out"] == {interp: 2, "not one of the promo's games": 10}
    # a thin quote is not a fair price: only liquid rows become candidates
    code, thin = _scan_cli(capsys, "--all", "--min-volume", "200000")
    f.write_text(json.dumps(thin))
    code, out = _cli(capsys, "boost", "--json", str(f), "--boost", "50%", "--bankroll", "175.98", "--top", "0",
                     "--ledger", empty)
    labels = {r["label"] for k in ("ranked", "below_bar", "ineligible") for r in out[k]}
    assert code == 0 and labels == {"Notre Dame ML", "BYU ML", "Notre Dame -10.5", "BYU +10.5"}
    # a scan cut to its top rows may miss the token's best use
    code, top = _scan_cli(capsys, "--top", "3")
    f.write_text(json.dumps(top))
    code, out = _cli(capsys, "boost", "--json", str(f), "--boost", "50%", "--ledger", empty)
    assert code == 1 and "--all" in out["message"]


def test_cli_kalshi_needs_inputs(capsys):
    code, out = _cli(capsys, "kalshi", "scan")
    assert code == 1 and "--league" in out["message"]
    code, out = _cli(capsys, "kalshi", "scan", "--league", "ncaaf",
                     "--markets-json", str(FIXTURES / "kalshi_ncaaf_markets_20261017.json"))
    assert code == 1 and "both" in out["message"]
    code, out = _cli(capsys, "kalshi", "scan", "--league", "ncaaf")
    assert code == 1 and "--date" in out["message"]
    code, out = _cli(capsys, "kalshi", "td")
    assert code == 1 and "--date" in out["message"]


def test_closing_price_from_last_trade_before_start(clock):
    seen = []
    trades = {"KXNBAGAME-26NOV14BKNMEM-MEM": "0.6300", "KXNBATOTAL-26NOV14BKNMEM-225": "0.5500"}

    def fetch(url, timeout=None, headers=None):
        seen.append(url)
        t = next(k for k in trades if k in url)
        return {"trades": [{"yes_price_dollars": trades[t], "created_time": "2026-11-15T00:59:59Z"}]}, {}

    one = K.closing_price(["KXNBAGAME-26NOV14BKNMEM-MEM"], "2026-11-15T01:00Z", fetch=fetch, sleep=clock.sleep)
    assert one["p_close"] == 0.63 and one["fair_american"] == "-170"
    assert one["fair_decimal"] == pytest.approx(1 / 0.63, abs=1e-4)
    assert one["other_decimal"] == pytest.approx(1 / 0.37, abs=1e-4)
    # the request asks for trades up to the start only, newest first, one of them
    assert "max_ts=1794704400" in seen[0] and "limit=1" in seen[0] and "/markets/trades?" in seen[0]
    # a NO side is 1 - YES; legs of a parlay multiply
    two = K.closing_price(["KXNBAGAME-26NOV14BKNMEM-MEM", "KXNBATOTAL-26NOV14BKNMEM-225:no"], "2026-11-15T01:00Z",
                          fetch=fetch, sleep=clock.sleep)
    assert [leg["p_close"] for leg in two["legs"]] == [0.63, 0.45]
    assert two["p_close"] == pytest.approx(0.63 * 0.45, abs=1e-4)


def test_closing_price_without_a_trade_has_no_price(clock):
    out = K.closing_price(["KXNBAGAME-X-Y"], "2026-11-15T01:00Z", fetch=lambda url, timeout=None: ({"trades": []}, {}),
                          sleep=clock.sleep)
    assert out["p_close"] is None and out["legs"][0]["reason"] == "no trade before the start"
    with pytest.raises(ValueError):
        K.closing_price(["KXNBAGAME-X-Y:maybe"], "2026-11-15T01:00Z", fetch=lambda url, timeout=None: ({}, {}),
                        sleep=clock.sleep)
    with pytest.raises(ValueError):
        K.closing_price(["KXNBAGAME-X-Y"], "tonight", fetch=lambda url, timeout=None: ({}, {}), sleep=clock.sleep)


def test_cli_kalshi_close_needs_inputs(capsys):
    code, out = _cli(capsys, "kalshi", "close", "--ticker", "KXNBAGAME-X-Y")
    assert code == 1 and "--before" in out["message"]
