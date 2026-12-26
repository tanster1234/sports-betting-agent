"""The NBA props paper test (scripts/nba_props): reading ESPN's lines, grading, the gate, and no look-ahead in the model."""
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts" / "nba_props"))
import daily  # noqa: E402
import lines as L  # noqa: E402

TIP = "2026-12-16T13:00Z"


def row(kind, athlete, price, line, open_price, open_line, updated=TIP, side="", open_side=""):
    return [str(kind), "", athlete, price, line, open_price, open_line, updated, side, open_side]


# ------------------------------------------------------------------------------ reading the feed

def test_compact_keeps_what_the_test_needs():
    item = {"type": {"id": "1", "name": "Total Points"}, "lastUpdated": TIP, "current": {"over": {}, "target": {}}, "open": {"target": {}},
            "athlete": {"$ref": "http://x/seasons/2027/athletes/6440?lang=en"},
            "odds": {"american": {"value": "-102", "open": "-106"}, "total": {"value": "9.5", "open": "10.5"}}}
    assert L.compact(item) == ["1", "Total Points", "6440", "-102", "9.5", "-106", "10.5", TIP, "over", ""]


def test_draftkings_pairs_first_row_is_the_over():
    rows = [row(3, "11", "-120", "7.5", "+105", "8.5"), row(3, "11", "-110", "7.5", "-135", "8.5"),
            row(3, "12", "-110", "4.5", "-110", "4.5"),                     # one side only: no line
            row(218, "11", "-110", "4.5", "-110", "4.5"), row(1, "", "-110", "4.5", "-110", "4.5")]
    (m,) = L.main_lines(rows)
    assert (m["market"], m["athlete"]) == (3, "11")
    assert m["open"] == (8.5, 2.05, pytest.approx(1 + 100 / 135))
    assert m["last"] == (7.5, pytest.approx(1 + 100 / 120), pytest.approx(1 + 100 / 110))


def test_draftkings_line_that_is_not_a_main_line_is_dropped():
    # +750 / -5000 is an alternate line, and sides quoted at different numbers are not a pair
    rows = [row(1, "11", "-110", "17.5", "+750", "26.5"), row(1, "11", "-110", "17.5", "-5000", "26.5")]
    (m,) = L.main_lines(rows)
    assert m["open"] == (None, None, None) and m["last"][0] == 17.5
    assert L.main_lines([row(1, "11", "-110", "17.5", "+750", "26.5"), row(1, "11", "-110", "18.5", "-5000", "26.5")]) == []


def test_espn_bet_takes_the_latest_main_pair_by_its_side_labels():
    rows = [row(1, "7", "-105", "11.5", "-105", "13.5", "2024-11-12T02:07Z", "under", "under"),
            row(1, "7", "-125", "11.5", "-125", "13.5", "2024-11-12T02:07Z", "over", "over"),
            row(1, "7", "-110", "12.5", "-125", "13.5", "2024-11-13T05:31Z", "over", "over"),
            row(1, "7", "-120", "12.5", "-105", "13.5", "2024-11-13T05:31Z", "under", "under"),
            row(1, "7", "-800", "5.5", "-800", "5.5", "2024-11-13T05:40Z", "over", "over"),
            row(1, "7", "+550", "5.5", "+550", "5.5", "2024-11-13T05:40Z", "under", "under")]
    (m,) = L.main_lines(rows, L.ESPN_BET)
    assert m["last"] == (12.5, pytest.approx(1 + 100 / 110), pytest.approx(1 + 100 / 120))
    assert m["open"][0] == 13.5


# ------------------------------------------------------------------------------ arithmetic

def test_fair_close_leans_away_from_the_over():
    for market in L.MARKETS:
        assert L.fair_close(market, 10.5, 1.9, 1.9) < 0.5
    # reb+ast carries the largest correction: an even price is really about a 47% over
    assert L.fair_close(89, 10.5, 1.9, 1.9) == pytest.approx(0.470, abs=0.001)


def test_close_value_same_line_and_moved_line():
    pick = {"market": 3, "side": "under", "line": 8.5, "price": 2.0}
    p = L.fair_close(3, 8.5, 1.9, 1.9)
    assert L.close_value(pick, (8.5, 1.9, 1.9)) == pytest.approx((1 - p) * 2 - 1)
    # the line falls to 7.5: our under 8.5 got better; rising to 9.5 made it worse; the over is the mirror image
    down, up = L.close_value(pick, (7.5, 1.9, 1.9)), L.close_value(pick, (9.5, 1.9, 1.9))
    assert down > L.close_value(pick, (8.5, 1.9, 1.9)) > up
    over = dict(pick, side="over")
    assert L.close_value(over, (7.5, 1.9, 1.9)) == pytest.approx(-down)
    assert L.close_value(pick, (None, None, None)) is None


def test_move_line_round_trip():
    p = L.move_line(0.55, 8.5, 9.5, 3.3)
    assert p < 0.55 and L.move_line(p, 9.5, 8.5, 3.3) == pytest.approx(0.55)


def test_results():
    assert [L.result_of("under", 7.5, 7), L.result_of("over", 7.5, 7), L.result_of("over", 7, 7)] == ["win", "loss", "push"]
    assert [L.profit(r, 1.9) for r in ("win", "loss", "push", "void")] == [pytest.approx(0.9), -1.0, 0.0, 0.0]


def test_cluster_mean_counts_a_game_once():
    m, se = L.cluster_mean([1, -1, 1, -1], [1, 2, 3, 4])
    assert (m, se) == (0, pytest.approx(0.5))
    _, together = L.cluster_mean([1, 1, -1, -1], [1, 1, 2, 2])
    assert together == pytest.approx(math.sqrt(8) / 4)


def test_gate_thresholds():
    games = list(range(120))
    good = [0.05 + (0.1 if i % 2 else -0.1) for i in games]
    assert L.gate(good[:99], games[:99], 9)["status"] == "collecting"
    assert L.gate(good, games, 6)["status"] == "collecting"                 # enough picks, too few days
    assert L.gate(good, games, 7)["status"] == "proven"
    assert L.gate([v - 0.04 for v in good], games, 9)["status"] == "watch"    # +1%: short of +2%
    assert L.gate([v - 0.06 for v in good], games, 9)["status"] == "stopped"
    # results far below zero veto a pass
    assert L.gate(good, games, 7, returns=[-1.0] * 100 + [0.9] * 20, rgames=games)["status"] == "watch"
    noisy = [0.004 + (0.5 if i % 2 else -0.5) for i in range(220)]
    assert L.gate(noisy, list(range(220)), 20)["status"] == "stopped"         # 200 picks and still no signal


# ------------------------------------------------------------------------------ grading and the second book

def pick(**kw):
    return dict(dict(id="1-5", game=1, athlete=5, player="Nikola Jokić", market=89, side="under", line=20.5, price=1.95, p=0.54, value=0.053,
                     open_line=21.5, open_price=1.9), **kw)


def test_grade_doc_fills_close_result_and_leaves_unfinished_alone():
    closes = {1: [{"market": 89, "athlete": "5", "open": (21.5, 1.9, 1.9), "last": (19.5, 1.9, 1.9)}]}
    stats = dict.fromkeys(L.STATS, 0.0)
    stats.update(rebounds=11.0, assists=8.0, points=40.0)
    doc = {"picks": [pick(), pick(id="1-6", athlete=6), pick(id="2-5", game=2)]}
    assert daily.grade_doc(doc, closes, {(1, 5): [stats[k] for k in L.STATS]}, {1}) == 2
    won, void, waiting = doc["picks"]
    assert (won["result"], won["actual"], won["ret"]) == ("win", 19.0, 0.95)
    assert won["close"] == [19.5, 1.9, 1.9] and won["close_value"] == pytest.approx(L.close_value(pick(), (19.5, 1.9, 1.9)), abs=1e-4)
    assert won["open_value"] > won["close_value"]                            # the opener, 21.5, was the better line
    assert (void["result"], void["ret"], void["close_value"]) == ("void", 0.0, None)
    assert "result" not in waiting


def test_best_offer_values_the_other_book_at_its_own_line():
    def quote(line, over, under, name="Nikola Jokic"):
        return [{"description": name, "point": line, "name": n, "price": p} for n, p in (("Over", over), ("Under", under))]
    best = daily.best_offer(pick(), quote(21.5, -110, -120) + quote(15.5, -900, 600) + quote(25.5, -110, -110, "Jamal Murray"))
    assert best["line"] == 21.5 and best["american"] == "-120"
    assert best["value"] > 0.053 - 0.1                                         # a point more room, a shorter price
    assert daily.best_offer(pick(), quote(20.5, -110, -110, "Someone Else")) is None


def test_team_names_match_only_their_own_game():
    game = {"away_team": "San Antonio Spurs", "home_team": "New York Knicks"}
    assert daily._teams_match("SA @ NY", game) and not daily._teams_match("NY @ SA", game)


# ------------------------------------------------------------------------------ the model (needs the research environment)

def test_history_never_sees_the_game_it_describes():
    np = pytest.importorskip("numpy")
    for name in ("scipy", "sklearn", "pyarrow"):
        pytest.importorskip(name)
    import model
    rng = np.random.default_rng(0)
    rows = []
    for g in range(60):
        for team, opp in ((1, 2), (2, 1)):
            for k in range(8):
                x = [20.0 + k] + [float(v) for v in rng.integers(0, 20, len(L.STATS) - 1)]
                rows.append(dict(game=g, ath=team * 100 + k, team=team, opp=opp, day=float(g * 2), season=2027, start=k < 5,
                                 home=team == 1, pos=k % 3, x=x))
    full = model.history(rows)
    keys = [k for k in full if k not in ("X", "prev")]
    cut = [r for r in rows if r["game"] < 40]
    # tonight's rows carry no result: same inputs as when the game is already in the archive
    tonight = [dict(r, x=[0.0] * len(L.STATS), future=True) for r in rows if r["game"] == 40]
    live = model.history(cut + tonight)
    a, b = full["gid"] == 40, live["gid"] == 40
    assert a.sum() == b.sum() == 16
    for k in keys:
        np.testing.assert_allclose(np.asarray(full[k][a], float), np.asarray(live[k][b], float), err_msg=k)
    # and the first game of all has no history
    assert np.isnan(full["E"][full["gid"] == 0]).all() and (full["ng"][full["gid"] == 0] == 0).all()
