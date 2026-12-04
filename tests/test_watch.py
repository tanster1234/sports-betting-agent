"""Line watch (betlab.watch): how long does a book's line stay better than the sharp price, and what is
it worth at the final price?

Snapshots here are hand-made except where the saved Oct 17, 2026 college-football scan is used.  No network.
"""

import copy
import json
import math
from datetime import datetime, timezone

import pytest

from betlab import kalshi as K
from betlab import watch as W
from betlab.cli import main
from betlab.fetch import FetchError
from betlab.odds import american_to_decimal, ev
from betlab.profile import DEFAULTS
from betlab.review import EDGE_BAR, MIN_CLOSES

PROFILE = copy.deepcopy(DEFAULTS)
START = "2026-12-03T00:30Z"


def row(price="-106", p_mid=0.525, game="Hornets @ Celtics", market="total", side="over", line=206.5, **kw):
    d = american_to_decimal(price)
    r = {"lg": "nba", "game": game, "start": START, "market": market, "side": side, "label": f"{side} {line}",
         "line": line, "price": price, "p_mid": p_mid, "p_low": round(p_mid - 0.005, 4), "push": 0.0,
         "ev_mid": round(p_mid * d - 1, 4), "book_p": 0.49, "liquid": True, "exact": True, "suspect": False,
         "tk": "KXNBATOTAL-26DEC02CHABOS-207", "tkp": None}
    r.update(kw)
    return r


def snap(hhmm, rows, leagues=("nba",), errors=None, day="2026-12-02"):
    return {"ts": f"{day}T{hhmm}:00Z", "leagues": list(leagues), "errors": errors or {}, "rows": rows}


def only(snaps):
    eps = W.episodes(snaps)
    assert len(eps) == 1
    return eps[0]


# ---------------------------------------------------------------------------
# snapshots
# ---------------------------------------------------------------------------

def test_snapshot_keeps_every_line_and_the_market_its_final_price_comes_from(fixture_json):
    scan = K.scan_games("ncaaf", fixture_json("espn_ncaaf_scoreboard_20261017.json"),
                        fixture_json("kalshi_ncaaf_markets_20261017.json")["markets"], PROFILE,
                        now_iso="2026-10-17T18:06:00Z")
    s = W.snapshot([scan, scan], "2026-10-17T18:06:00Z")              # a line seen in two scans is kept once
    assert s["ts"] == "2026-10-17T18:06:00Z" and s["leagues"] == ["ncaaf"] and s["errors"] == {}
    assert len(s["rows"]) == 18
    tcu = next(r for r in s["rows"] if r["label"] == "TCU +4.5")
    assert tcu == {"lg": "ncaaf", "eid": "401856832", "game": "TCU @ Baylor", "start": "2026-10-17T23:00Z",
                   "market": "spread", "side": "away", "label": "TCU +4.5", "line": 4.5, "price": "-110",
                   "p_mid": 0.505, "p_low": 0.5, "push": 0.0, "ev_mid": -0.0359, "book_p": 0.5, "liquid": True,
                   "exact": True, "suspect": False, "tk": "KXNCAAFSPREAD-26OCT17TCUBAY-BAY5:no", "tkp": None,
                   "tko": None}
    ml = next(r for r in s["rows"] if r["label"] == "Baylor ML")      # a moneyline: both teams' markets
    assert (ml["tk"], ml["tko"]) == ("KXNCAAFGAME-26OCT16TCUBAY-BAY", "KXNCAAFGAME-26OCT16TCUBAY-TCU")
    utep = next(r for r in s["rows"] if r["label"] == "UTEP +7")      # whole number: the two strikes around it
    assert utep["tkp"] == ["KXNCAAFSPREAD-26OCT17SJSUUTEP-SJSU7", "KXNCAAFSPREAD-26OCT17SJSUUTEP-SJSU8"]
    assert next(r for r in s["rows"] if r["label"] == "Over 46.5")["tk"] is None     # between strikes


def test_snapshot_records_leagues_that_failed():
    s = W.snapshot([{"league": "nba", "rows": []}], "2026-12-02T13:00:00Z", errors={"nhl": "HTTP 429"})
    assert s["leagues"] == ["nba"] and s["errors"] == {"nhl": "HTTP 429"} and s["rows"] == []


def test_snapshots_round_trip_through_files_in_time_order(tmp_path):
    a, b = snap("13:15", [row()]), snap("13:00", [row(price="-108")])
    pa, pb = W.write_snapshot(tmp_path, a), W.write_snapshot(tmp_path, b)
    assert pa.name == "131500Z.json.gz" and pa.parent.name == "2026-12-02" and pa.parent.parent.name == "snapshots"
    assert [s["ts"] for s in W.read_snapshots(tmp_path)] == [b["ts"], a["ts"]]
    assert W.read_snapshots(tmp_path)[1] == a and pb.exists()
    assert W.read_snapshots(tmp_path / "nothing-here") == []


# ---------------------------------------------------------------------------
# which lines count, and how long they lasted
# ---------------------------------------------------------------------------

def test_a_line_counts_only_with_a_clean_sharp_price_and_the_edge():
    assert W.qualifies(row())                                         # -106 at 52.5%: +2.0%
    assert not W.qualifies(row(price="-110"))                         # +0.2%: under the 1% edge
    assert W.qualifies(row(price="-110"), min_edge=0.0)
    for flaw in ({"liquid": False}, {"exact": False}, {"ev_mid": None}):
        assert not W.qualifies(row(**flaw))
    # over 5 points from the book's own price: still the edge, but more likely a mismatch than a slow line
    assert W.qualifies(row(suspect=True)) and W.far(row(suspect=True)) and not W.far(row())


def test_episode_runs_while_the_line_keeps_qualifying_and_the_book_moving_ends_it():
    e = only([snap("13:00", [row()]), snap("13:15", [row()]), snap("13:30", [row(price="-112")])])
    assert (e["first"], e["last"], e["end"]) == ("2026-12-02T13:00:00Z", "2026-12-02T13:15:00Z", "2026-12-02T13:30:00Z")
    assert e["seen_min"] == 15 and e["upper_min"] == 30 and e["n_seen"] == 2 and e["nth"] == 1
    assert e["reason"] == "book moved"
    assert e["price"] == "-106" and e["p_mid"] == 0.525 and e["ev"] == row()["ev_mid"]
    assert e["hrs"] == 11.5                                           # first seen 11.5 h before the 00:30Z start
    assert e["key"] == "nba|Hornets @ Celtics|2026-12-03T00:30Z|total|over|206.5"
    assert e["tk"] == "KXNBATOTAL-26DEC02CHABOS-207" and e["tkp"] is None


def test_why_an_episode_ended():
    def end(*later):
        return only([snap("13:00", [row()]), *later])

    assert end(snap("13:15", [row(p_mid=0.50)]))["reason"] == "sharp moved"            # same price, lower fair chance
    assert end(snap("13:15", [row(price="-112", p_mid=0.50)]))["reason"] == "both moved"
    moved = end(snap("13:15", [row(line=205.5, p_mid=0.5)]))          # the book changed its number
    assert moved["reason"] == "line moved" and moved["seen_min"] == 0 and moved["upper_min"] == 15
    assert end(snap("13:15", [row(price="-115", game="Magic @ Mavericks")]))["reason"] == "taken down"
    still = end(snap("13:15", [row()]))                               # still there when the data ends
    assert still["reason"] is None and still["end"] is None and still["upper_min"] is None and still["seen_min"] == 15


def test_a_corrected_start_time_does_not_split_a_line_or_a_game():
    """ESPN corrects a start time and keeps the game's id: still one line of one game, starting when the
    latest snapshot says."""
    first, corrected = "2026-12-03T01:00Z", "2026-12-03T00:30Z"
    snaps = [snap("13:00", [row(eid="401", start=first)]), snap("13:15", [row(eid="401", start=corrected)]),
             snap("13:30", [row(eid="401", start=corrected, price="-112")])]
    e = only(snaps)
    assert e["key"] == "nba|401|total|over|206.5" and W.game_key(row(eid="401")) == "nba|401"
    assert e["n_seen"] == 2 and e["reason"] == "book moved"
    assert e["start"] == corrected and e["cutoff"] == corrected and e["hrs"] == 11.5
    rep = W.report(snaps, {e["key"]: {"p": 0.56, "push": 0.0}})
    assert rep["lines"]["qualified"] == 1 and rep["value"]["n"] == 1 and rep["value"]["games"] == 1
    assert W.line_key(row()) == "nba|Hornets @ Celtics|2026-12-03T00:30Z|total|over|206.5"   # no id: label and start


def test_a_game_put_back_keeps_its_lines_running_past_the_start_first_shown():
    """A delayed game: the start first shown passes, ESPN shows a later one, and the line is still there."""
    first, later = "2026-12-03T00:30Z", "2026-12-03T01:30Z"
    e = only([snap("00:00", [row(eid="401", start=first)], day="2026-12-03"),
              snap("00:15", [row(eid="401", start=later)], day="2026-12-03"),
              snap("00:45", [row(eid="401", start=later)], day="2026-12-03"),
              snap("01:00", [row(eid="401", start=later, price="-115")], day="2026-12-03")])
    assert (e["n_seen"], e["seen_min"], e["upper_min"], e["reason"]) == (3, 45, 60, "book moved")
    assert e["start"] == later and e["cutoff"] == later and e["hrs"] == 1.5


def test_final_price_is_cut_off_where_the_game_left_the_board_before_its_listed_start():
    """A listed start can be wrong.  A game gone from the pregame board before it may have started, so the
    last moment its price is known to be a pregame price is its last sighting."""
    listed = "2026-12-03T01:00Z"
    there = [snap("00:00", [row(eid="401", start=listed)], day="2026-12-03"),
             snap("00:15", [row(eid="401", start=listed)], day="2026-12-03")]
    e = only(there + [snap("00:45", [], day="2026-12-03")])           # gone 15 minutes before the listed start
    assert e["start"] == listed and e["cutoff"] == "2026-12-03T00:15:00Z" and e["reason"] == "taken down"
    asked = []

    def fetch(url, timeout=None, headers=None):
        asked.append(url)
        return {"trades": [{"yes_price_dollars": "0.5200", "created_time": "2026-12-03T00:14:00Z"}]}, {}

    assert W.fetch_close(e, fetch=fetch, sleep=lambda s: None)["p"] == 0.52
    assert f"max_ts={int(datetime(2026, 12, 3, 0, 15, tzinfo=timezone.utc).timestamp())}" in asked[0]
    # a failed scan is not the game leaving the board, and neither is a game still there when the data ends
    failed = there + [snap("00:45", [], leagues=(), errors={"nba": "HTTP 429"}, day="2026-12-03"),
                      snap("01:15", [], day="2026-12-03")]
    assert only(failed)["cutoff"] == listed and only(there)["cutoff"] == listed
    # lines taken down and put back: the game is on the board again, so its start is the cut-off again
    back = there + [snap("00:30", [], day="2026-12-03"), snap("00:45", [row(eid="401", start=listed, price="-115")],
                                                               day="2026-12-03")]
    assert only(back)["cutoff"] == listed and only(back)["reason"] == "taken down"


def test_an_edge_that_grows_does_not_end_the_episode():
    """The sharp price runs away from a book that has not moved, until the gap to the book's own no-vig price
    passes 5 points and the row is flagged suspect.  That is the slowest line of all, not the end of one."""
    wide = dict(p_mid=0.595, suspect=True)
    e = only([snap("13:00", [row()]), snap("13:15", [row(**wide)]), snap("13:30", [row(**wide)]),
              snap("13:45", [row(price="-150", **wide)])])
    assert e["n_seen"] == 3 and e["seen_min"] == 30 and e["upper_min"] == 45 and e["reason"] == "book moved"
    assert not e["far"] and [x["ev"] for x in e["later"]] == [row(**wide)["ev_mid"]] * 2


def test_a_thin_sharp_quote_is_no_news():
    """One snapshot with a wide or stopped quote says nothing about the line: the book has not moved and
    neither, as far as anyone can tell, has the sharp price.  It ends nothing and it adds nothing."""
    snaps = [snap("13:00", [row()]), snap("13:15", [row()]), snap("13:30", [row(liquid=False)]),
             snap("13:45", [row()]), snap("14:00", [row()])]
    e = only(snaps)
    assert e["n_seen"] == 4 and e["seen_min"] == 60 and e["reason"] is None
    assert [x["min"] for x in e["later"]] == [15, 45, 60]            # nothing recorded at the thin snapshot
    assert W.report(snaps, {})["lasted"]["still_there"]["30"] == {"n": 1, "share": 1.0}
    # an edge grown past 5 points and one thin quote: still one line, still counted, never listed as set aside
    wide = dict(p_mid=0.595, suspect=True)
    grown = [snap("13:00", [row()]), snap("13:15", [row(**wide)]), snap("13:30", [row(liquid=False, **wide)]),
             snap("13:45", [row(**wide)]), snap("14:00", [row(**wide)])]
    assert only(grown)["n_seen"] == 4 and W.report(grown, {})["lines"]["far"] == 0
    # what the next clean quote shows decides it, and the line may have gone any time since its last clean sighting
    moved = only([snap("13:00", [row()]), snap("13:15", [row(liquid=False)]), snap("13:30", [row(p_mid=0.50)])])
    assert (moved["reason"], moved["seen_min"], moved["upper_min"]) == ("sharp moved", 0, 30)
    for flaw in ({"exact": False}, {"ev_mid": None}):
        assert only([snap("13:00", [row()]), snap("13:15", [row(**flaw)])])["reason"] is None


def test_a_line_counts_from_its_first_snapshot_within_range():
    """First seen 10 points off (a wrong match, a stale feed?), then within 5 points with the edge intact: from
    that snapshot it is a line like any other, counted once, and not on the list of those set aside."""
    off, near = dict(p_mid=0.60, suspect=True), dict(p_mid=0.545)
    snaps = [snap("13:00", [row(**off)]), snap("13:15", [row(**near)]), snap("13:30", [row(**near)]),
             snap("13:45", [row(**near)])]
    eps = W.episodes(snaps)
    assert [(e["far"], e["nth"], e["first"][11:16], e["reason"], e["seen_min"]) for e in eps] == [
        (True, 1, "13:00", "came into range", 0), (False, 1, "13:15", None, 30)]
    assert eps[1]["ev"] == row(**near)["ev_mid"] and eps[1]["p_mid"] == 0.545
    rep = W.report(snaps, {})
    assert rep["lines"] == {"clean": 1, "qualified": 1, "share": 1.0, "reopened": 0, "far": 0}
    assert [d["far"] for d in rep["detail"]] == [False]
    # counted, gone, then back 10 points off: it was counted once and is not listed as set aside as well
    back = W.report([snap("13:00", [row()]), snap("13:15", [row(price="-115")]), snap("13:30", [row(**off)])], {})
    assert (back["lines"]["qualified"], back["lines"]["far"]) == (1, 0) and len(back["detail"]) == 1


def test_a_line_first_seen_far_from_the_books_own_price_is_listed_but_not_counted():
    """Already over 5 points off when first seen: a wrong match or a stale feed is likelier than a slow book.
    It is watched and shown with its final price, and kept out of every count and of the verdict."""
    odd = dict(game="Magic @ Mavericks", p_mid=0.60, suspect=True, tk="KXNBATOTAL-26DEC02ORLDAL-219")
    snaps = [snap("13:00", [row(), row(**odd)]), snap("13:15", [row(), row(**odd)]),
             snap("13:30", [row(), row(price="-160", **odd)]), snap("13:45", [row(), row(**odd)])]
    eps = W.episodes(snaps)
    assert [(e["game"], e["far"], e["nth"], e["seen_min"]) for e in eps] == [
        ("Hornets @ Celtics", False, 1, 45), ("Magic @ Mavericks", True, 1, 15), ("Magic @ Mavericks", True, 2, 0)]
    rep = W.report(snaps, {eps[1]["key"]: {"p": 0.60, "push": 0.0}})
    assert rep["lines"] == {"clean": 1, "qualified": 1, "share": 1.0, "reopened": 0, "far": 1}
    assert rep["lasted"]["n"] == 1 and rep["ended"] == {"still there": 1} and rep["value"]["n"] == 0
    assert [(d["game"], d["far"], d["at_close"]) for d in rep["detail"]] == [
        ("Hornets @ Celtics", False, None), ("Magic @ Mavericks", True, round(0.60 * american_to_decimal("-106") - 1, 4))]
    md = W.render_markdown(rep)
    assert "1 more was that much better only while over 5 points from the book's own price" in md
    assert "listed below, not counted" in md
    assert "over 206.5 (Magic @ Mavericks), not counted" in md


def test_a_game_gone_from_the_board_for_good_has_no_final_price_from_hours_before_its_start():
    """Lines pulled for good in the afternoon, or a postponed game: the last trade while the game was still
    listed is a price from when the line was first seen, and would make every such line look like a winner.
    Gone more than an hour before the listed start means no final price, and nothing is asked of the exchange."""
    listed = "2026-12-03T01:00Z"
    asked = []

    def fetch(url, timeout=None, headers=None):
        asked.append(url)
        return {"trades": [{"yes_price_dollars": "0.5300", "created_time": "2026-12-02T13:29:00Z"}]}, {}

    e = only([snap("13:00", [row(eid="401", start=listed)]), snap("13:30", [row(eid="401", start=listed)]),
              snap("13:45", [])])
    assert e["cutoff"] == "2026-12-02T13:30:00Z" and e["start"] == listed
    assert W.fetch_close(e, fetch=fetch, sleep=lambda s: None) == {
        "p": None, "reason": "the game left the board more than an hour before its listed start"}
    assert not asked
    # exactly an hour before is still the benefit of the doubt (a start listed an hour late)
    hour = only([snap("23:45", [row(eid="401", start=listed)]), snap("00:00", [row(eid="401", start=listed)],
                                                                    day="2026-12-03"),
                 snap("00:15", [], day="2026-12-03")])
    assert hour["cutoff"] == "2026-12-03T00:00:00Z"
    made = {"trades": [{"yes_price_dollars": "0.5300", "created_time": "2026-12-02T23:59:00Z"}]}
    assert W.fetch_close(hour, fetch=lambda url, timeout=None, headers=None: (made, {}), sleep=lambda s: None)["p"] == 0.53


def test_the_three_hours_are_measured_from_the_start_not_from_the_cut_off():
    """Left the board 45 minutes early with a last trade three and a half hours before the listed start: under
    three hours before the cut-off, but not a closing price."""
    listed = "2026-12-03T01:00Z"
    e = only([snap("13:00", [row(eid="401", start=listed)]), snap("00:15", [row(eid="401", start=listed)], day="2026-12-03"),
              snap("00:30", [], day="2026-12-03")])
    assert e["cutoff"] == "2026-12-03T00:15:00Z"
    old = {"trades": [{"yes_price_dollars": "0.5300", "created_time": "2026-12-02T21:30:00Z"}]}
    assert W.fetch_close(e, fetch=lambda url, timeout=None, headers=None: (old, {}), sleep=lambda s: None) == {
        "p": None, "reason": "no trade in the last 3 hours before the start"}


def test_a_failed_scan_does_not_end_an_episode():
    e = only([snap("13:00", [row()]), snap("13:15", [], leagues=(), errors={"nba": "HTTP 429"}),
              snap("13:30", [row()]), snap("13:45", [row(price="-115")])])
    assert e["n_seen"] == 2 and e["seen_min"] == 30 and e["upper_min"] == 45 and e["reason"] == "book moved"


def test_the_start_of_the_game_ends_an_episode():
    late = [snap("00:00", [row()], day="2026-12-03"), snap("00:15", [row()], day="2026-12-03"),
            snap("00:45", [], day="2026-12-03")]                      # the game started at 00:30
    e = only(late)
    assert e["reason"] == "game started" and e["seen_min"] == 15 and e["upper_min"] == 30 and e["end"] == "2026-12-03T00:30:00Z"


def test_a_line_that_comes_back_is_a_second_episode():
    eps = W.episodes([snap("13:00", [row()]), snap("13:15", [row(price="-112")]), snap("13:30", [row()]),
                      snap("13:45", [row(price="-112")])])
    assert [(e["nth"], e["first"][11:16], e["reason"]) for e in eps] == [(1, "13:00", "book moved"), (2, "13:30", "book moved")]


def test_later_sightings_are_kept_for_a_bettor_who_acts_on_an_alert():
    e = only([snap("13:00", [row()]), snap("13:15", [row(price="-104")]), snap("13:30", [row(price="-105")]),
              snap("13:45", [row(price="-115")])])
    assert e["later"] == [{"min": 15, "price": "-104", "ev": row(price="-104")["ev_mid"]},
                          {"min": 30, "price": "-105", "ev": row(price="-105")["ev_mid"]}]
    assert W.delayed_price(e, 10) == "-104" and W.delayed_price(e, 20) == "-105" and W.delayed_price(e, 31) is None


# ---------------------------------------------------------------------------
# the final price
# ---------------------------------------------------------------------------

def _trades(prices):
    def fetch(url, timeout=None, headers=None):
        t = next((k for k in sorted(prices, key=len, reverse=True) if f"ticker={k}&" in url), None)
        if t is None or prices[t] is None:
            return {"trades": []}, {}
        return {"trades": [{"yes_price_dollars": prices[t], "created_time": "2026-12-03T00:29:00Z"}]}, {}
    return fetch


def test_final_price_is_the_last_trade_before_the_start():
    e = only([snap("13:00", [row()])])
    c = W.fetch_close(e, fetch=_trades({"KXNBATOTAL-26DEC02CHABOS-207": "0.4600"}), sleep=lambda s: None)
    assert c == {"p": 0.46, "push": 0.0, "at": "2026-12-03T00:29:00Z"}
    assert W.value(c, "-106") == pytest.approx(ev(0.46, american_to_decimal("-106")), abs=1e-9)
    under = only([snap("13:00", [row(side="under", tk="KXNBATOTAL-26DEC02CHABOS-207:no")])])
    assert W.fetch_close(under, fetch=_trades({"KXNBATOTAL-26DEC02CHABOS-207": "0.4600"}), sleep=lambda s: None)["p"] == 0.54


def test_final_price_of_a_whole_number_line_includes_the_push():
    pair = ["KXNFLSPREAD-X-KC3", "KXNFLSPREAD-X-KC4"]                 # wins by over 2.5 / over 3.5
    fav = only([snap("13:00", [row(market="spread", side="away", line=-3.0, tk=pair[1], tkp=pair)])])
    dog = only([snap("13:00", [row(market="spread", side="home", line=3.0, tk=pair[0] + ":no", tkp=pair)])])
    fetch = _trades({pair[0]: "0.5300", pair[1]: "0.4400"})
    cf, cd = W.fetch_close(fav, fetch=fetch, sleep=lambda s: None), W.fetch_close(dog, fetch=fetch, sleep=lambda s: None)
    assert cf["p"] == 0.44 and cf["push"] == pytest.approx(0.09) and cd["p"] == 0.47 and cd["push"] == pytest.approx(0.09)
    assert W.value(cf, "-105") == pytest.approx(ev(0.44, american_to_decimal("-105"), 0.09), abs=1e-9)


def test_no_trade_means_no_final_price():
    e = only([snap("13:00", [row()])])
    c = W.fetch_close(e, fetch=_trades({"KXNBATOTAL-26DEC02CHABOS-207": None}), sleep=lambda s: None)
    assert c["p"] is None and c["reason"] == "no trade before the start" and W.value(c, "-106") is None
    assert W.fetch_close(only([snap("13:00", [row(tk=None)])]), fetch=_trades({}), sleep=lambda s: None) == {
        "p": None, "reason": "no exact market for this line"}


def test_moneyline_final_price_is_normalised_over_both_teams_like_its_mid():
    """A moneyline qualifies on its mid normalised over the two teams' markets, which rarely add up to 1.
    Its final price is measured the same way, or one market's raw trade would flatter every moneyline."""
    home, away = "KXNBAGAME-26DEC02CHABOS-BOS", "KXNBAGAME-26DEC02CHABOS-CHA"
    e = only([snap("13:00", [row(market="moneyline", side="home", line=None, tk=home, tko=away)])])
    c = W.fetch_close(e, fetch=_trades({home: "0.6100", away: "0.4100"}), sleep=lambda s: None)
    assert c == {"p": round(0.61 / 1.02, 4), "push": 0.0, "at": "2026-12-03T00:29:00Z"}
    one_sided = W.fetch_close(e, fetch=_trades({home: "0.6100", away: None}), sleep=lambda s: None)
    assert one_sided == {"p": None, "reason": "no trade before the start"}


def test_a_stale_last_trade_is_not_a_final_price():
    """The last trade has to be news: made after the line was first seen and in the last three hours before
    the start.  An older one says what the line was worth before anyone could have bet it."""
    def close(e, when, tickers=None):
        def fetch(url, timeout=None, headers=None):
            stale = tickers is None or any(f"ticker={t}&" in url for t in tickers)
            at = when if stale else "2026-12-03T00:29:00Z"
            return {"trades": [{"yes_price_dollars": "0.4600", "created_time": at}]}, {}
        return W.fetch_close(e, fetch=fetch, sleep=lambda s: None)

    e = only([snap("13:00", [row()])])                                # first seen 13:00Z, starts 00:30Z
    assert close(e, "2026-12-02T21:30:00.868286Z") == {"p": 0.46, "push": 0.0, "at": "2026-12-02T21:30:00.868286Z"}
    assert close(e, "2026-12-02T23:59:03.76357Z")["p"] == 0.46        # five decimals, as the exchange sends them
    assert close(e, "2026-12-02T21:29:59Z") == {"p": None, "reason": "no trade in the last 3 hours before the start"}
    assert close(e, "2026-12-02T12:59:59Z") == {"p": None, "reason": "no trade since the line was first seen"}
    late = only([snap("00:15", [row()], day="2026-12-03")])           # first seen 15 minutes before the start
    assert close(late, "2026-12-03T00:10:00Z") == {"p": None, "reason": "no trade since the line was first seen"}
    assert close(late, "2026-12-03T00:15:00Z")["p"] == 0.46
    assert close(e, "not a time") == {"p": None, "reason": "no usable trade time"}
    # every market the price is built from has to be fresh: here the lower strike of a whole-number line is not
    pair = ["KXNFLSPREAD-X-KC3", "KXNFLSPREAD-X-KC4"]
    whole = only([snap("13:00", [row(market="spread", side="away", line=-3.0, tk=pair[1], tkp=pair)])])
    assert close(whole, "2026-12-02T15:00:00Z", tickers=[pair[0]]) == {
        "p": None, "reason": "no trade in the last 3 hours before the start"}


def test_a_price_built_from_two_markets_needs_trades_made_close_together():
    """A moneyline is normalised over two markets and a whole-number line reads its push from two strikes.
    If one last traded hours before the other, the two numbers describe different moments and their mix
    describes none."""
    def close(e, stale_ticker, when):
        def fetch(url, timeout=None, headers=None):
            old = f"ticker={stale_ticker}&" in url
            return {"trades": [{"yes_price_dollars": "0.4500" if old else "0.6000",
                                "created_time": when if old else "2026-12-03T00:29:00Z"}]}, {}
        return W.fetch_close(e, fetch=fetch, sleep=lambda s: None)

    apart = {"p": None, "reason": "its markets last traded more than 30 minutes apart"}
    home, away = "KXNBAGAME-26DEC02CHABOS-BOS", "KXNBAGAME-26DEC02CHABOS-CHA"
    ml = only([snap("13:00", [row(market="moneyline", side="home", line=None, tk=home, tko=away)])])
    assert close(ml, away, "2026-12-02T21:31:00Z") == apart          # both in the last three hours, three hours apart
    assert close(ml, away, "2026-12-02T23:58:59Z") == apart
    assert close(ml, away, "2026-12-02T23:59:00Z")["p"] == round(0.60 / 1.05, 4)
    pair = ["KXNFLSPREAD-X-KC3", "KXNFLSPREAD-X-KC4"]                 # the push sits between the two strikes
    whole = only([snap("13:00", [row(market="spread", side="away", line=-3.0, tk=pair[1], tkp=pair)])])
    assert close(whole, pair[0], "2026-12-02T22:00:00Z") == apart
    one = only([snap("13:00", [row()])])                              # one market: nothing to be apart from
    assert close(one, "none", "")["p"] == 0.60


def test_closes_are_fetched_once_after_the_start_for_first_sightings_only(tmp_path):
    def mavs(price="-106"):
        return row(price=price, game="Magic @ Mavericks", tk="KXNBATOTAL-26DEC02ORLDAL-219")

    for s in (snap("13:00", [row(), mavs()]), snap("13:15", [row(price="-112"), mavs("-112")]),
              snap("13:30", [row(), mavs("-112")])):                     # the Celtics line comes back at 13:30
        W.write_snapshot(tmp_path, s)
    calls = []

    def fetch(url, timeout=None, headers=None):
        calls.append(url)
        return {"trades": [{"yes_price_dollars": "0.5000", "created_time": "2026-12-03T00:29:00Z"}]}, {}

    early = W.update_closes(tmp_path, now_iso="2026-12-02T23:00:00Z", fetch=fetch, sleep=lambda s: None)
    assert early == {"fetched": 0, "failed": 0, "waiting": 2, "stored": 0} and not calls   # the games have not started
    done = W.update_closes(tmp_path, now_iso="2026-12-03T01:00:00Z", fetch=fetch, sleep=lambda s: None)
    assert done == {"fetched": 2, "failed": 0, "waiting": 0, "stored": 2} and len(calls) == 2
    again = W.update_closes(tmp_path, now_iso="2026-12-03T02:00:00Z", fetch=fetch, sleep=lambda s: None)
    assert again == {"fetched": 0, "failed": 0, "waiting": 0, "stored": 2} and len(calls) == 2   # kept, not asked again
    closes = json.loads((tmp_path / "closes.json").read_text())
    assert set(closes) == {"nba|Hornets @ Celtics|2026-12-03T00:30Z|total|over|206.5",
                           "nba|Magic @ Mavericks|2026-12-03T00:30Z|total|over|206.5"}


_TRADE = {"trades": [{"yes_price_dollars": "0.5000", "created_time": "2026-12-03T00:29:00Z"}]}


def _lines(tmp_path, n, **kw):
    rows = [row(game=f"Away {i} @ Home {i}", tk=f"KXNBATOTAL-GAME{i}", **kw) for i in range(n)]
    W.write_snapshot(tmp_path, snap("13:00", rows))
    return rows


def test_final_prices_are_fetched_for_lines_set_aside_too(tmp_path):
    W.write_snapshot(tmp_path, snap("13:00", [row(p_mid=0.60, suspect=True)]))
    out = W.update_closes(tmp_path, now_iso="2026-12-03T01:00:00Z",
                          fetch=lambda url, timeout=None, headers=None: (_TRADE, {}), sleep=lambda s: None)
    assert (out["fetched"], out["stored"]) == (1, 1) and W.load_closes(tmp_path)[W.line_key(row())]["p"] == 0.5


def test_a_line_first_seen_out_of_range_is_judged_from_the_snapshot_it_counted_from(tmp_path):
    """Its final price has to be a trade made since it counted (13:15), not since it was first set aside (13:00)."""
    start = "2026-12-02T14:00Z"
    for s in (snap("13:00", [row(p_mid=0.60, suspect=True, start=start)]), snap("13:15", [row(p_mid=0.545, start=start)])):
        W.write_snapshot(tmp_path, s)
    trade = {"trades": [{"yes_price_dollars": "0.5500", "created_time": "2026-12-02T13:10:00Z"}]}
    W.update_closes(tmp_path, now_iso="2026-12-02T14:05:00Z",
                    fetch=lambda url, timeout=None, headers=None: (trade, {}), sleep=lambda s: None)
    assert W.load_closes(tmp_path) == {
        W.line_key(row(start=start)): {"p": None, "reason": "no trade since the line was first seen"}}


def test_a_failed_fetch_loses_nothing_else_and_is_given_up_after_a_day(tmp_path):
    rows = _lines(tmp_path, 3)
    calls = []

    def fetch(url, timeout=None, headers=None):
        calls.append(url)
        if "ticker=KXNBATOTAL-GAME1&" in url:
            raise FetchError("HTTP 404: no such market")
        return _TRADE, {}

    out = W.update_closes(tmp_path, now_iso="2026-12-03T01:00:00Z", fetch=fetch, sleep=lambda s: None)
    assert out == {"fetched": 2, "failed": 1, "waiting": 1, "stored": 2}
    closes = W.load_closes(tmp_path)
    assert closes[W.line_key(rows[0])]["p"] == 0.5 and closes[W.line_key(rows[2])]["p"] == 0.5
    assert closes[W.line_key(rows[1])] == {"p": None, "reason": "could not be fetched (FetchError)", "retry": 1}
    out = W.update_closes(tmp_path, now_iso="2026-12-03T01:15:00Z", fetch=fetch, sleep=lambda s: None)
    assert out == {"fetched": 0, "failed": 1, "waiting": 1, "stored": 2} and len(calls) == 4       # asked again
    # a day after the start it has only ever failed: recorded as missing, and not asked for again
    out = W.update_closes(tmp_path, now_iso="2026-12-04T00:30:00Z", fetch=fetch, sleep=lambda s: None)
    assert out == {"fetched": 0, "failed": 0, "waiting": 0, "stored": 3} and len(calls) == 4
    assert W.load_closes(tmp_path)[W.line_key(rows[1])] == {"p": None, "reason": "could not be fetched (FetchError)"}


def test_final_prices_are_on_disk_as_soon_as_they_arrive(tmp_path):
    _lines(tmp_path, 3)

    def fetch(url, timeout=None, headers=None):
        if "ticker=KXNBATOTAL-GAME2&" in url:
            raise KeyboardInterrupt                                   # the job is killed during the third fetch
        return _TRADE, {}

    with pytest.raises(KeyboardInterrupt):
        W.update_closes(tmp_path, now_iso="2026-12-03T01:00:00Z", fetch=fetch, sleep=lambda s: None)
    assert len(W.load_closes(tmp_path)) == 2


def test_a_run_stops_when_the_exchange_is_not_answering(tmp_path):
    _lines(tmp_path, 5)
    calls = []

    def down(url, timeout=None, headers=None):
        calls.append(url)
        raise FetchError("HTTP 404")

    out = W.update_closes(tmp_path, now_iso="2026-12-03T01:00:00Z", fetch=down, sleep=lambda s: None)
    assert out == {"fetched": 0, "failed": 2, "waiting": 5, "stored": 0} and len(calls) == 2
    assert [c.get("retry") for c in W.load_closes(tmp_path).values()] == [1, 1]       # remembered, not answered


def test_lines_that_keep_failing_do_not_hold_up_later_games(tmp_path):
    stuck = [row(game=f"Away {i} @ Home {i}", tk=f"KXNBATOTAL-STUCK{i}") for i in range(2)]      # started 00:30Z
    fresh = row(game="Kings @ Suns", start="2026-12-03T03:00Z", tk="KXNBATOTAL-FRESH")
    W.write_snapshot(tmp_path, snap("13:00", stuck + [fresh]))

    def fetch(url, timeout=None, headers=None):
        if "STUCK" in url:
            raise FetchError("HTTP 404")
        return {"trades": [{"yes_price_dollars": "0.5000", "created_time": "2026-12-03T02:59:00Z"}]}, {}

    out = W.update_closes(tmp_path, now_iso="2026-12-03T04:00:00Z", fetch=fetch, sleep=lambda s: None)
    assert out == {"fetched": 1, "failed": 2, "waiting": 2, "stored": 1}
    assert [k for k, c in W.load_closes(tmp_path).items() if W.settled(c)] == [W.line_key(fresh)]


# ---------------------------------------------------------------------------
# the report
# ---------------------------------------------------------------------------

def _mean_t(xs):
    m = sum(xs) / len(xs)
    se = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1) / len(xs))
    return m, m / se


def _three_games():
    """Celtics over: seen 13:00-13:30, book moves 13:45.  Mavericks over: seen 13:00 only, sharp moves.
    Thunder spread: both sides of one game do not occur; one line seen 13:15, still open at the end (14:00).
    A fourth line never qualifies."""
    a = dict(game="Hornets @ Celtics", tk="KXNBATOTAL-26DEC02CHABOS-207")
    b = dict(game="Magic @ Mavericks", tk="KXNBATOTAL-26DEC02ORLDAL-219", line=218.5)
    c = dict(game="Nets @ Thunder", market="spread", side="home", line=-11.5, tk="KXNBASPREAD-26DEC02BKNOKC-OKC12")
    dull = row(price="-115", game="Kings @ Suns", tk="KXNBATOTAL-26DEC02SACPHX-230")
    return [snap("13:00", [row(**a), row(**b), dull]),
            snap("13:15", [row(price="-104", **a), row(p_mid=0.50, **b), row(**c), dull]),
            snap("13:30", [row(**a), row(p_mid=0.50, **b), row(**c), dull]),
            snap("13:45", [row(price="-112", **a), row(p_mid=0.50, **b), row(**c), dull]),
            snap("14:00", [row(price="-112", **a), row(p_mid=0.50, **b), row(**c), dull])]


def test_report_how_often_how_long_and_why():
    rep = W.report(_three_games(), {})
    assert rep["window"] == {"from": "2026-12-02T13:00:00Z", "to": "2026-12-02T14:00:00Z", "snapshots": 5, "every_min": 15.0}
    assert rep["lines"] == {"clean": 4, "qualified": 3, "share": 0.75, "reopened": 0, "far": 0}
    # Celtics lasted 30 (gone by 45), Mavericks 0 (gone by 15), Thunder 45 and still open: not yet watched for an hour
    assert rep["lasted"]["still_there"] == {"15": {"n": 3, "share": round(2 / 3, 4)}, "30": {"n": 3, "share": round(2 / 3, 4)},
                                            "60": {"n": 2, "share": 0.0}, "120": {"n": 2, "share": 0.0},
                                            "240": {"n": 2, "share": 0.0}}
    # the two that ended while watched: last seen after 30 and 0 minutes, found gone after 45 and 15
    assert (rep["lasted"]["n"], rep["lasted"]["ended"]) == (3, 2)
    assert (rep["lasted"]["median_min"], rep["lasted"]["median_max"]) == (15, 30)
    assert rep["ended"] == {"book moved": 1, "sharp moved": 1, "still there": 1}
    assert rep["value"]["n"] == 0 and rep["verdict"]["status"] == "collecting"
    assert rep["verdict"]["why"] == f"{MIN_CLOSES} more games with a final price needed"


def test_still_there_counts_only_lines_that_could_be_watched_that_long():
    def still(snaps):
        return W.report(snaps, {})["lasted"]["still_there"]

    def at(hhmmss, rows):
        return {"ts": f"2026-12-02T{hhmmss}Z", "leagues": ["nba"], "errors": {}, "rows": rows}

    nothing = {"n": 0, "share": None}
    # first seen 20 minutes before its game: it says something about 15 minutes and nothing about 30 or more
    late = [snap("00:10", [row()], day="2026-12-03"), snap("00:25", [row()], day="2026-12-03"),
            snap("00:40", [], day="2026-12-03")]
    assert still(late) == {"15": {"n": 1, "share": 1.0}, "30": nothing, "60": nothing, "120": nothing, "240": nothing}
    # a line whose league could not be scanned since was not seen gone, whatever other leagues' snapshots say
    blind = [snap("13:00", [row()]), snap("13:15", [], leagues=("nhl",), errors={"nba": "HTTP 429"}),
             snap("13:30", [], leagues=("nhl",), errors={"nba": "HTTP 429"})]
    assert still(blind)["15"] == nothing and still(blind)["30"] == nothing
    # snapshots are never exactly 15 minutes apart: a check up to 5 minutes early is the 15-minute check
    assert still([at("13:08:30", [row()]), at("13:22:10", [row()])])["15"] == {"n": 1, "share": 1.0}
    assert still([at("13:08:30", [row()]), at("13:22:10", [row(price="-115")])])["15"] == {"n": 1, "share": 0.0}
    assert still([at("13:08:30", [row()]), at("13:17:00", [row()])])["15"] == nothing      # 8.5 minutes is too early
    # found gone at a late check: it counts against the mark, never for it
    assert still([snap("13:00", [row()]), snap("13:40", [row(price="-115")])])["15"] == {"n": 1, "share": 0.0}
    # first seen 20 minutes before its game and found gone 15 minutes later: that says something about the
    # 15-minute mark and nothing about 30, which this line could never have reached
    short = [snap("00:10", [row()], day="2026-12-03"), snap("00:25", [row(price="-115")], day="2026-12-03")]
    assert still(short) == {"15": {"n": 1, "share": 0.0}, "30": nothing, "60": nothing, "120": nothing, "240": nothing}
    # the game started before the next snapshot: no check happened, so nothing is known
    cut = [snap("00:14", [row()], day="2026-12-03"), snap("00:31", [], day="2026-12-03")]
    assert still(cut)["15"] == nothing and W.report(cut, {})["lasted"]["ended"] == 0


def test_report_values_each_game_once_at_the_final_price():
    snaps = _three_games()
    closes = {"nba|Hornets @ Celtics|2026-12-03T00:30Z|total|over|206.5": {"p": 0.46, "push": 0.0},
              "nba|Magic @ Mavericks|2026-12-03T00:30Z|total|over|218.5": {"p": 0.56, "push": 0.0},
              "nba|Nets @ Thunder|2026-12-03T00:30Z|spread|home|-11.5": {"p": None, "reason": "no trade before the start"}}
    v = W.report(snaps, closes)["value"]
    d = american_to_decimal("-106")
    vals = [0.46 * d - 1, 0.56 * d - 1]
    m, t = _mean_t(vals)
    assert v["n"] == 2 and v["games"] == 2 and v["no_final_price"] == 1
    assert v["at_first_sight"] == pytest.approx(row()["ev_mid"], abs=1e-4)
    assert v["at_close"] == pytest.approx(m, abs=1e-4) and v["t"] == pytest.approx(t, abs=1e-3) and v["positive"] == 0.5
    # a bettor acting 10+ minutes after the first sighting: Celtics at -104 (13:15), Mavericks already gone
    late = W.report(snaps, closes)["delayed"]
    assert late == {"minutes": 10, "n": 1, "games": 1, "gone": 1, "at_close": round(0.46 * american_to_decimal("-104") - 1, 4),
                    "t": None}


def test_two_lines_of_one_game_count_as_one_game():
    a = dict(game="Hornets @ Celtics")
    snaps = [snap("13:00", [row(**a), row(market="moneyline", side="home", line=None, tk="KXNBAGAME-26DEC02CHABOS-BOS", **a),
                            row(game="Magic @ Mavericks", tk="KXNBATOTAL-26DEC02ORLDAL-219")])]
    closes = {"nba|Hornets @ Celtics|2026-12-03T00:30Z|total|over|206.5": {"p": 0.50, "push": 0.0},
              "nba|Hornets @ Celtics|2026-12-03T00:30Z|moneyline|home|None": {"p": 0.54, "push": 0.0},
              "nba|Magic @ Mavericks|2026-12-03T00:30Z|total|over|206.5": {"p": 0.56, "push": 0.0}}
    v = W.report(snaps, closes)["value"]
    d = american_to_decimal("-106")
    m, t = _mean_t([(0.50 * d - 1 + 0.54 * d - 1) / 2, 0.56 * d - 1])
    assert v["n"] == 3 and v["games"] == 2 and v["at_close"] == pytest.approx(m, abs=1e-4) and v["t"] == pytest.approx(t, abs=1e-3)


def _trade_before(url, price="0.5000"):
    """A trade made one minute before the cut-off the request asks for."""
    made = datetime.fromtimestamp(int(url.split("max_ts=")[1].split("&")[0]) - 60, timezone.utc)
    return {"trades": [{"yes_price_dollars": price, "created_time": made.strftime("%Y-%m-%dT%H:%M:%SZ")}]}, {}


def test_lines_whose_fetch_failed_go_to_the_back_of_the_queue(tmp_path):
    """Two lines that always fail are listed ahead of three that answer.  The first run stops at the two; the
    next asks the three first.  And the next evening's failing lines cannot keep the first evening's out of
    reach for ever: what has only ever failed is recorded as missing a day after its start."""
    def bad(i, **kw):
        return row(game=f"Away {i} @ Home {i}", tk=f"KXNBATOTAL-STUCK{i}", **kw)

    def good(i, **kw):
        return row(game=f"Road {i} @ Host {i}", tk=f"KXNBATOTAL-FINE{i}", **kw)

    asked = []

    def fetch(url, timeout=None, headers=None):
        asked.append(url.split("ticker=KXNBATOTAL-")[1].split("&")[0])
        if "STUCK" in url:
            raise FetchError("HTTP 404")
        return _trade_before(url)

    def run(now):
        del asked[:]
        return W.update_closes(tmp_path, now_iso=now, fetch=fetch, sleep=lambda s: None)

    W.write_snapshot(tmp_path, snap("13:00", [bad(0), bad(1), good(0), good(1), good(2)]))
    assert run("2026-12-03T01:00:00Z") == {"fetched": 0, "failed": 2, "waiting": 5, "stored": 0}
    assert run("2026-12-03T01:15:00Z") == {"fetched": 3, "failed": 2, "waiting": 2, "stored": 3}
    assert asked == ["FINE0", "FINE1", "FINE2", "STUCK0", "STUCK1"]
    late = "2026-12-04T00:30Z"                                        # the next evening, two more that always fail
    W.write_snapshot(tmp_path, snap("13:00", [bad(2, start=late), bad(3, start=late), good(3, start=late)],
                                    day="2026-12-03"))
    assert run("2026-12-04T00:45:00Z") == {"fetched": 0, "failed": 2, "waiting": 3, "stored": 5}
    assert asked == ["STUCK2", "STUCK3"]                              # the first evening's two are not asked again
    assert run("2026-12-04T01:00:00Z") == {"fetched": 1, "failed": 2, "waiting": 2, "stored": 6}
    assert asked == ["FINE3", "STUCK2", "STUCK3"]
    closes = W.load_closes(tmp_path)
    assert closes[W.line_key(bad(0))] == {"p": None, "reason": "could not be fetched (FetchError)"}
    assert closes[W.line_key(bad(2, start=late))] == {"p": None, "reason": "could not be fetched (FetchError)", "retry": 2}
    assert sum(1 for c in closes.values() if c.get("p") == 0.5) == 4


def test_report_shows_lines_still_waiting_for_a_final_price_and_why_others_have_none():
    """A stall must show where the report is read: lines whose game has started and that have no answer yet."""
    names = ("Hornets @ Celtics", "Magic @ Mavericks", "Kings @ Suns")
    snaps = [snap("00:00", [row(game=g) for g in names], day="2026-12-03"), snap("00:45", [], day="2026-12-03")]
    closes = {W.line_key(row(game=names[1])): {"p": None, "reason": "no trade since the line was first seen"}}
    rep = W.report(snaps, closes)
    assert rep["value"]["waiting"] == 2 and rep["value"]["no_final_price"] == 1
    assert rep["value"]["missing"] == {"no trade since the line was first seen": 1}
    md = W.render_markdown(rep)
    assert "2 lines whose game has started are still waiting for a final price" in md
    assert "1 line has no final price: no trade since the line was first seen (1)" in md
    before = W.report(snaps[:1], {})["value"]                        # the games have not started: nothing is late
    assert before["waiting"] == 0 and before["missing"] == {}
    assert "waiting for a final price" not in W.render_markdown(W.report(snaps[:1], {}))
    # the snapshots stopped before the games started (the window ended, or the scans are failing too): what
    # counts is the time the report is written
    assert W.report(snaps[:1], {}, now="2026-12-03T02:00:00Z")["value"]["waiting"] == 3
    assert W.report(snaps[:1], {}, now="2026-12-03T00:29:00Z")["value"]["waiting"] == 0
    # a fetch that failed and will be tried again is waiting, not missing
    failed = {W.line_key(row(game=names[0])): {"p": None, "reason": "could not be fetched (FetchError)", "retry": 2}}
    v = W.report(snaps, failed)["value"]
    assert (v["waiting"], v["no_final_price"], v["missing"]) == (3, 0, {})


def test_first_sight_and_final_price_are_averaged_the_same_way():
    """One game with three lines and one with a single, better line.  Nothing moves, so 'when first seen' and
    'at the final price' are the same number: both count each game once."""
    a = dict(game="Hornets @ Celtics")
    lines = [row(**a), row(market="moneyline", side="home", line=None, **a),
             row(market="spread", side="home", line=-3.5, **a), row(game="Magic @ Mavericks", p_mid=0.56)]
    v = W.report([snap("13:00", lines)], {W.line_key(r): {"p": r["p_mid"], "push": 0.0} for r in lines})["value"]
    per_game = (row()["ev_mid"] + row(p_mid=0.56)["ev_mid"]) / 2
    assert v["n"] == 4 and v["games"] == 2
    assert v["at_first_sight"] == pytest.approx(per_game, abs=1e-4) and v["at_close"] == pytest.approx(per_game, abs=1e-4)


def test_verdict_uses_the_review_thresholds_fixed_in_advance():
    assert (MIN_CLOSES, EDGE_BAR) == (30, 0.02)
    assert W.verdict(29, 0.08, 5.0) == {"status": "collecting", "why": "1 more game with a final price needed"}
    assert W.verdict(30, 0.05, 2.0)["status"] == "proven"
    assert W.verdict(30, 0.05, 1.9)["status"] == "collecting"
    assert W.verdict(30, 0.019, 3.0)["status"] == "watch"
    assert W.verdict(30, -0.01, -1.0)["status"] == "stopped"
    assert W.verdict(40, -0.01, -0.5)["status"] == "watch"
    assert "book was not slow" in W.verdict(30, -0.03, -2.0)["why"]


def test_markdown_report_reads_in_plain_words():
    closes = {"nba|Hornets @ Celtics|2026-12-03T00:30Z|total|over|206.5": {"p": 0.46, "push": 0.0},
              "nba|Magic @ Mavericks|2026-12-03T00:30Z|total|over|218.5": {"p": 0.56, "push": 0.0}}
    md = W.render_markdown(W.report(_three_games(), closes))
    assert md.startswith("# Line watch")
    for phrase in ("3 of 4 lines", "at least 1% better than the sharp price", "Still there after 15 minutes: 67%",
                   "the book moved its price 1", "the sharp price moved 1", "2 lines in 2 games", "28 more games"):
        assert phrase in md, phrase
    assert "ev_mid" not in md and "nth" not in md
    assert "as ESPN shows them, which can trail the app" in md       # the limit of this measurement, said plainly
    one = W.render_markdown(W.report([snap("13:00", [row()])], {}))
    assert "1 snapshot at 2026-12-02T13:00:00Z." in one and "1 of 1 lines" in one
    assert W.render_markdown(W.report([], {})) == "# Line watch\n\nNo snapshots yet.\n"


# ---------------------------------------------------------------------------
# taking a snapshot
# ---------------------------------------------------------------------------

def test_dates_are_today_and_tomorrow_in_eastern_time():
    assert W.et_dates(datetime(2026, 12, 4, 3, 30, tzinfo=timezone.utc)) == ["20261203", "20261204"]   # 10:30 PM ET Dec 3
    assert W.et_dates(datetime(2026, 12, 4, 13, 0, tzinfo=timezone.utc), days=3) == ["20261204", "20261205", "20261206"]


def test_snap_scans_every_league_and_survives_one_failure(tmp_path):
    seen = []

    def scanner(league, dates, profile, now_iso):
        seen.append((league, tuple(dates)))
        if league == "nhl":
            raise RuntimeError("HTTP 429 from the exchange")
        return [{"league": league, "rows": []} for _ in dates]

    now = datetime(2026, 12, 4, 13, 7, 9, tzinfo=timezone.utc)
    out = W.snap(tmp_path, leagues=("nba", "nhl"), profile=PROFILE, now=now, scanner=scanner)
    assert seen == [("nba", ("20261204", "20261205")), ("nhl", ("20261204", "20261205"))]
    assert out["status"] == "ok" and out["leagues"] == ["nba"] and out["errors"] == {"nhl": "RuntimeError: HTTP 429 from the exchange"}
    assert out["file"].endswith("snapshots/2026-12-04/130709Z.json.gz") and out["rows"] == 0
    assert W.read_snapshots(tmp_path)[0]["errors"] == out["errors"]


def test_snap_fails_loudly_when_nothing_could_be_scanned(tmp_path):
    def broken(league, dates, profile, now_iso):
        raise RuntimeError("no network")

    out = W.snap(tmp_path, leagues=("nba",), profile=PROFILE, now=datetime(2026, 12, 4, 13, 0, tzinfo=timezone.utc),
                 scanner=broken)
    assert out["status"] == "failed" and W.read_snapshots(tmp_path) == []


def test_snap_stops_after_the_measuring_window(tmp_path):
    def never(*a):
        raise AssertionError("no scan after the window")

    out = W.snap(tmp_path, leagues=("nba",), profile=PROFILE, now=datetime(2026, 12, 21, 13, 0, tzinfo=timezone.utc),
                 scanner=never, until="2026-12-20")
    assert out == {"status": "window over", "until": "2026-12-20"}
    ok = W.snap(tmp_path, leagues=("nba",), profile=PROFILE, now=datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc),
                scanner=lambda *a: [], until="2026-12-20")              # still Dec 20 in Eastern time
    assert ok["status"] == "ok"


def test_scan_league_fetches_the_exchange_once_for_all_dates(fixture_json):
    sb, mk = fixture_json("espn_ncaaf_scoreboard_20261017.json"), fixture_json("kalshi_ncaaf_markets_20261017.json")["markets"]
    urls = []

    def fetch(url, timeout=None, headers=None):
        urls.append(url)
        if "espn.com" in url:
            return sb, {}
        series = next(s for s in mk if f"series_ticker={s}" in url)
        return {"markets": mk[series], "cursor": ""}, {}

    scans = W.scan_league("ncaaf", ["20261017", "20261018"], PROFILE, "2026-10-17T18:06:00Z", fetch=fetch, sleep=lambda s: None)
    assert len(scans) == 2 and len(scans[0]["rows"]) == 18 and scans[0]["league"] == "ncaaf"
    assert sum("espn.com" in u for u in urls) == 2 and sum("/markets?" in u for u in urls) == 3


# ---------------------------------------------------------------------------
# command line
# ---------------------------------------------------------------------------

def test_cli_watch_report_and_close(tmp_path, capsys, monkeypatch):
    for s in _three_games():
        W.write_snapshot(tmp_path, s)
    monkeypatch.setattr(W, "_now", lambda: datetime(2026, 12, 2, 20, 0, tzinfo=timezone.utc))
    assert main(["watch", "report", "--data", str(tmp_path)]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["lines"]["qualified"] == 3 and rep["verdict"]["status"] == "collecting" and rep["value"]["waiting"] == 0
    assert main(["watch", "report", "--data", str(tmp_path), "--format", "md"]) == 0
    assert capsys.readouterr().out.startswith("# Line watch")
    assert main(["watch", "close", "--data", str(tmp_path)]) == 0     # before the games start: nothing to fetch
    assert json.loads(capsys.readouterr().out) == {"fetched": 0, "failed": 0, "waiting": 3, "stored": 0}
    # after the start, with an exchange that does not answer: said in the exit code, and the report counts the wait
    monkeypatch.setattr(W, "_now", lambda: datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc))

    def down(e, fetch=None, sleep=None):
        raise FetchError("HTTP 503")

    monkeypatch.setattr(W, "fetch_close", down)
    assert main(["watch", "close", "--data", str(tmp_path)]) == 1
    assert json.loads(capsys.readouterr().out) == {"fetched": 0, "failed": 2, "waiting": 3, "stored": 0}
    assert main(["watch", "report", "--data", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["value"]["waiting"] == 3


def test_cli_watch_snap_exits_non_zero_when_the_scan_fails(tmp_path, capsys, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("no network")

    monkeypatch.setattr(W, "scan_league", broken)
    assert main(["watch", "snap", "--data", str(tmp_path), "--leagues", "nba"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "failed"
