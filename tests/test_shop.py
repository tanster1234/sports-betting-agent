import copy
import json
from pathlib import Path

import pytest

from betlab import kalshi as K
from betlab import shop
from betlab.cli import main
from betlab.profile import DEFAULTS

FIXTURES = Path(__file__).resolve().parent / "fixtures"
EXAMPLE = str(Path(__file__).resolve().parent.parent / "config" / "profile.example.json")


@pytest.fixture
def scan_rows(fixture_json):
    """The real Oct 17, 2026 slate: TCU @ Baylor, Notre Dame @ BYU, San José St @ UTEP (18 DraftKings rows)."""
    sb = fixture_json("espn_ncaaf_scoreboard_20261017.json")
    mk = fixture_json("kalshi_ncaaf_markets_20261017.json")["markets"]
    return K.scan_games("ncaaf", sb, mk, copy.deepcopy(DEFAULTS), now_iso="2026-10-17T18:06:00Z")["rows"]


def _o(event, home, away, start, book, market, name, price, point=None):
    """One row of The Odds API as ``odds_api.normalize`` gives it."""
    return {"event_id": event, "commence_time": start, "home": home, "away": away, "book": book, "market": market,
            "name": name, "description": None, "point": point, "price": price}


TCU = ("e1", "Baylor Bears", "TCU Horned Frogs", "2026-10-17T23:00:00Z")
ND = ("e2", "BYU Cougars", "Notre Dame Fighting Irish", "2026-10-17T23:30:00Z")
SJ = ("e3", "UTEP Miners", "San José State Spartans", "2026-10-18T01:00:00Z")
FD = [
    _o(*TCU, "fanduel", "h2h", "TCU Horned Frogs", 172), _o(*TCU, "fanduel", "h2h", "Baylor Bears", -210),
    _o(*TCU, "fanduel", "spreads", "TCU Horned Frogs", -108, 4.5), _o(*TCU, "fanduel", "spreads", "Baylor Bears", -112, -4.5),
    _o(*TCU, "fanduel", "totals", "Over", -110, 50.5), _o(*TCU, "fanduel", "totals", "Under", -110, 50.5),
    _o(*ND, "fanduel", "totals", "Over", -112, 46.5), _o(*ND, "fanduel", "totals", "Under", -108, 46.5),
    # FanDuel hangs Notre Dame -11.5, the scan priced -10.5: no price at the same line
    _o(*ND, "fanduel", "spreads", "Notre Dame Fighting Irish", -110, -11.5), _o(*ND, "fanduel", "spreads", "BYU Cougars", -110, 11.5),
    _o(*SJ, "fanduel", "h2h", "San José State Spartans", -270), _o(*SJ, "fanduel", "h2h", "UTEP Miners", 220),
    _o(*SJ, "fanduel", "spreads", "San José State Spartans", -105, -7.0), _o(*SJ, "fanduel", "spreads", "UTEP Miners", -115, 7.0),
]
PIN = [
    _o(*TCU, "pinnacle", "h2h", "TCU Horned Frogs", 168), _o(*TCU, "pinnacle", "h2h", "Baylor Bears", -189),
    _o(*TCU, "pinnacle", "spreads", "TCU Horned Frogs", -104, 4.5), _o(*TCU, "pinnacle", "spreads", "Baylor Bears", -106, -4.5),
    _o(*ND, "pinnacle", "totals", "Over", -108, 46.5), _o(*ND, "pinnacle", "totals", "Under", -102, 46.5),
]


def _by_label(cands):
    return {c["label"]: c for c in cands}


def test_the_fair_chance_is_the_lower_of_the_two_sharp_prices(scan_rows):
    out = shop.book_candidates(scan_rows, FD + PIN, "fanduel", sport="ncaaf")
    c = _by_label(out["candidates"])
    tcu = c["TCU ML (TCU @ Baylor)"]                       # exchange 35.15%, Pinnacle no-vig 35.78%
    assert (tcu["price"], tcu["p_kalshi"], tcu["p_pin"], tcu["p_win"], tcu["p_low"]) == (172, 0.3515, 0.3578, 0.3515, 0.3465)
    assert (tcu["market"], tcu["game"], tcu["sport"], tcu["book"]) == ("moneyline", "TCU @ Baylor", "NCAAF", "FanDuel")
    assert tcu["start"] == "2026-10-17T23:00Z" and tcu["kalshi_event"].startswith("KXNCAAFGAME-")
    bay = c["Baylor ML (TCU @ Baylor)"]                    # exchange 64.85%, Pinnacle 64.22%: Pinnacle is lower
    assert (bay["price"], bay["p_win"], bay["p_low"]) == (-210, 0.6422, 0.6422)
    spread = c["TCU +4.5 (TCU @ Baylor)"]
    assert (spread["price"], spread["p_kalshi"], spread["p_pin"], spread["p_win"]) == (-108, 0.505, 0.4976, 0.4976)
    assert all(x["liquid"] and x["exact_strike"] and not x["suspect"] for x in (tcu, bay, spread))


def test_one_sharp_price_alone_is_taken_at_its_cautious_end(scan_rows):
    c = _by_label(shop.book_candidates(scan_rows, FD + PIN, "fanduel", sport="ncaaf")["candidates"])
    over = c["Over 50.5 (TCU @ Baylor)"]                   # no Pinnacle total: the exchange's bid end, not its mid
    assert (over["price"], over["p_kalshi"], over["p_pin"], over["p_win"], over["p_low"]) == (-110, 0.485, None, 0.48, 0.48)
    sj = c["San José St -7 (San José St @ UTEP)"]          # accents and St/State; the push chance rides along
    assert (sj["price"], sj["p_win"], sj["p_push"]) == (-105, 0.46, 0.07)
    assert "p_push" not in over


def test_a_line_between_strikes_counts_only_when_pinnacle_has_the_same_line(scan_rows):
    c = _by_label(shop.book_candidates(scan_rows, FD + PIN, "fanduel", sport="ncaaf")["candidates"])
    over = c["Over 46.5 (Notre Dame @ BYU)"]               # exchange estimate between 44.5 and 47.5; Pinnacle has 46.5
    assert (over["p_kalshi"], over["p_pin"], over["p_win"]) == (0.525, 0.5072, 0.5072) and over["exact_strike"] is True
    alone = _by_label(shop.book_candidates(scan_rows, FD, "fanduel", sport="ncaaf")["candidates"])["Over 46.5 (Notre Dame @ BYU)"]
    assert alone["exact_strike"] is False and alone["p_pin"] is None        # the boost and quiet-day screens drop it


def test_lines_the_book_does_not_hang_are_counted_not_guessed(scan_rows):
    out = shop.book_candidates(scan_rows, FD + PIN, "fanduel", sport="ncaaf")
    assert len(out["candidates"]) == 12 and out["missing"] == 6 and out["scan_rows"] == 18
    assert "Notre Dame -10.5 (Notre Dame @ BYU)" not in _by_label(out["candidates"])      # FanDuel is at -11.5
    assert out["unmatched_games"] == []
    none = shop.book_candidates(scan_rows, PIN, "fanduel", sport="ncaaf")
    assert none["candidates"] == [] and none["missing"] == 18


def test_pro_teams_match_on_the_nickname_and_one_name_never_fits_both():
    row = {"game": "Jazz @ Warriors", "start": "2026-12-02T03:10Z", "market": "moneyline", "side": "home",
           "label": "Warriors ML", "line": None, "price": "-188", "p_mid": 0.635, "p_low": 0.63, "push": 0.0,
           "exact": True, "liquid": True, "kalshi_event": "KXNBAGAME-26DEC01UTAGSW"}
    gsw = ("n1", "Golden State Warriors", "Utah Jazz", "2026-12-02T03:10:00Z")
    odds = [_o(*gsw, "fanduel", "h2h", "Golden State Warriors", -188), _o(*gsw, "fanduel", "h2h", "Utah Jazz", 158),
            _o(*gsw, "pinnacle", "h2h", "Golden State Warriors", -182), _o(*gsw, "pinnacle", "h2h", "Utah Jazz", 163)]
    c = shop.book_candidates([row], odds, "fanduel", sport="nba")["candidates"][0]
    # Pinnacle -182 / +163 is 63.42% without the vig, under the exchange's 63.5%
    assert (c["label"], c["price"], c["p_pin"], c["p_win"]) == ("Warriors ML (Jazz @ Warriors)", -188, 0.6342, 0.6342)
    assert shop.match_team("Miami Hurricanes", "Miami", "Miami OH") == 0
    assert shop.match_team("Miami (OH) RedHawks", "Miami", "Miami OH") == 1
    assert shop.match_team("Kansas State Wildcats", "Kansas", "Oklahoma St") is None      # not Kansas
    other = [{**o, "home": "Los Angeles Lakers", "away": "Boston Celtics", "name": o["name"]} for o in odds]
    out = shop.book_candidates([row], other, "fanduel", sport="nba")
    assert out["candidates"] == [] and out["unmatched_games"] == ["Jazz @ Warriors"]


def test_a_sport_the_exchange_does_not_list_is_priced_off_pinnacle_alone():
    duke = ("c1", "Florida Gators", "Duke Blue Devils", "2026-12-02T02:30:00Z")
    odds = [_o(*duke, "fanduel", "spreads", "Duke Blue Devils", -102, 3.5), _o(*duke, "fanduel", "spreads", "Florida Gators", -120, -3.5),
            _o(*duke, "pinnacle", "spreads", "Duke Blue Devils", -108, 3.5), _o(*duke, "pinnacle", "spreads", "Florida Gators", -104, -3.5),
            _o(*duke, "fanduel", "totals", "Over", -110, 151.5), _o(*duke, "fanduel", "totals", "Under", -110, 151.5),
            _o(*duke, "pinnacle", "totals", "Over", -105, 152.5), _o(*duke, "pinnacle", "totals", "Under", -107, 152.5)]
    cands = shop.sharp_candidates(odds, "fanduel", sport="ncaab")
    c = _by_label(cands)
    assert set(c) == {"Duke Blue Devils +3.5 (Duke Blue Devils @ Florida Gators)",
                      "Florida Gators -3.5 (Duke Blue Devils @ Florida Gators)"}        # totals: different numbers
    d = c["Duke Blue Devils +3.5 (Duke Blue Devils @ Florida Gators)"]
    # Pinnacle -108 (Duke) / -104 (Florida) is 50.48% / 49.52% without the vig
    assert (d["price"], d["p_win"], d["p_pin"], d["market"], d["book"], d["sport"]) == (-102, 0.5048, 0.5048, "spread", "FanDuel", "NCAAB")
    assert d["p_win"] + c["Florida Gators -3.5 (Duke Blue Devils @ Florida Gators)"]["p_win"] == pytest.approx(1.0, abs=1e-4)
    assert d["start"] == "2026-12-02T02:30:00Z" and d["game"] == "Duke Blue Devils @ Florida Gators"


def test_cli_shop_feeds_the_boost_pricer(tmp_path, capsys, scan_rows):
    scan = tmp_path / "scan.json"
    scan.write_text(json.dumps({"league": "ncaaf", "rows": scan_rows}))
    odds = tmp_path / "odds.json"
    odds.write_text(json.dumps({"ncaaf": FD + PIN}))
    assert main(["shop", "--scan", str(scan), "--odds", str(odds), "--odds-key", "ncaaf", "--book", "fanduel",
                 "--sport", "ncaaf"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["book"] == "FanDuel" and len(out["candidates"]) == 12 and out["missing"] == 6
    cands = tmp_path / "cands.json"
    cands.write_text(json.dumps(out))
    assert main(["boost", "--json", str(cands), "--boost", "30%", "--bankroll", "193.23", "--profile", EXAMPLE,
                 "--ledger", str(tmp_path / "bets.jsonl")]) == 0
    res = json.loads(capsys.readouterr().out)
    # the Notre Dame total without Pinnacle would be dropped; here Pinnacle backs it, so all 12 are priced
    assert len(res["ranked"]) + len(res["below_bar"]) + len(res["ineligible"]) == 12 and "filtered_out" not in res
    assert len(res["ranked"]) == 10 and len(res["ineligible"]) == 2          # -210 and -270 are shorter than -200
    best = res["best"]                                                        # most expected dollars, not most EV
    assert (best["label"], best["boosted_american"], best["boosted_ev_pct"], best["stake"]) == \
        ("Under 50.5 (TCU @ Baylor)", "+118", 11.27, 4.0)
    tcu = next(r for r in res["ranked"] if r["label"] == "TCU ML (TCU @ Baylor)")
    assert (tcu["boosted_american"], tcu["boosted_ev_pct"]) == ("+224", 13.75)
    assert main(["shop", "--odds", str(odds), "--odds-key", "ncaaf", "--book", "fanduel", "--sport", "ncaaf"]) == 0
    assert [c["p_kalshi"] for c in json.loads(capsys.readouterr().out)["candidates"]] == [None] * 6       # Pinnacle only
