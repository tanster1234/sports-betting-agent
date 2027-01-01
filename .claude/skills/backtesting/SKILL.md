---
name: backtesting
description: >
  Design, run and critique betting backtests without fooling yourself: walk-forward evaluation
  with no look-ahead, betting the price actually available (opener vs close) including vig,
  CLV as the primary metric, bootstrap confidence intervals, multiple-testing discipline and
  sample-size math — with a ready-to-run 2026 WNBA backtest against real DraftKings openers and
  closers. Use when someone wants to test a model, system, trend, "angle", tout record or
  staking plan, asks "would this have made money?", or shares backtest results to evaluate.
---

# Backtesting

Most published betting backtests are wrong in one of five ways: look-ahead, betting prices that
weren't available, ignoring vig/pushes, tiny samples, or picking the best of many tries. The
engine in `betlab/backtest.py` makes the first three impossible and reports what you need to
judge the last two.

## Run the bundled WNBA test

Model fit on 2013–2025, then walk-forward through all 340 games of 2026 against DraftKings:

```bash
python3 -m betlab backtest --markets total --price-at open --model-weight 0.35
python3 -m betlab backtest --markets spread total moneyline --price-at close
python3 -m betlab backtest --markets total --price-at open --sweep model_weight=none,0.5,0.35,0.2
python3 -m betlab backtest --markets total --price-at open --model-weights '{"total":0.35}' --bets-out bets.json
```
Flags: `--min-ev`, `--kelly`, `--start/--end`, `--no-playoffs`, `--min-disagreement` (points).
The summary has record, ROI with bootstrap 95% CI, average model-claimed EV, **average CLV with
t-stat** (when pricing at the open), final bankroll and max drawdown, by market.

What it found (details in `.claude/skills/wnba-betting/references/calibration.md` §11):
raw model EVs of 10–26% were fiction; spreads/ML showed no edge (one +5% ROI came with negative
CLV — luck); **totals vs openers had significant positive CLV (+6.0%, t = 2.9 at weight 0.35)**;
nothing beat closing lines. 24 configurations were tried, so even the good row is optimistic.

## Rules the engine enforces

1. **No look-ahead.** A date's games are all priced before the model learns any of their
   results (`tests/test_backtest_fetch_cli.py::test_backtest_has_no_lookahead` proves it).
2. **Real prices.** Bets use the opener or closer actually posted, with its vig; never the
   devigged line.
3. **Real grading.** Pushes on integer lines; moneylines settle on the winner.
4. **Real staking.** Fractional Kelly on the running bankroll with a per-bet cap.
5. **Honest summaries.** Bootstrap CI on ROI; CLV t-stat; `configs_tried` warning on sweeps.

## Judging any backtest (yours or someone else's)

| Question | Bad sign |
|---|---|
| Were inputs known at bet time? | Uses season-end stats, final injury lists, closing lines to pick openers |
| Which price was bet? | "Closing line" for a strategy that needs early bets, or no vig |
| How many bets? | < 300 for sides/totals; ROI CI that spans 0 |
| How many variants were tried? | Thresholds/filters chosen after seeing results; no out-of-sample period |
| CLV? | Positive ROI with zero or negative CLV = luck |
| Mechanism? | A trend with no reason to persist ("teams in green jerseys on Tuesdays") |
| Stability? | Edge concentrated in one month/team; disappears when one season is removed |

Sample-size anchor: to show a true +3% ROI is not luck at -110 you need ~3,900 bets
(`report.bets_needed`). CLV converges far faster — a few hundred bets — which is why it is the
primary metric.

## Bring your own data

`run_backtest(games, lines, model_factory, cfg)` needs:
- `games`: dicts with `game_id, season, date (YYYY-MM-DD), home, away, home_pts, away_pts,
  neutral, season_type` — any sport.
- `lines`: dicts with `game_id, date` and any of `spread_home_{open,close}`,
  `spread_price_home_*`, `spread_price_away_*`, `total_*`, `over_price_*`, `under_price_*`,
  `ml_home_*`, `ml_away_*` (American odds).
- `model_factory`: returns an object with `update(game)` and
  `predict(home, away, date, season=, neutral=, playoff=)` → `.mu .sd .total_mu .total_sd`
  (e.g. `KalmanRatings(RatingParams(...))` with sport-appropriate HCA/sigma).

## Already tested (don't re-run blind)

Run here on Dec 1, 2026; the data is not bundled, so these are findings to check, not numbers to
quote as current. The scripts and the designs written before the runs are in
`scripts/research/2026-12-01-no-boost/`.

- **DraftKings main lines vs the exchange** (daily morning scans, Nov 2 - Dec 1, 2026; 3,977 liquid,
  exact rows; NBA, NHL, NFL, college football): mean cost 4.66% of stake; 56 rows at least fair;
  5 cleared the value rule. The exchange leads DraftKings: against DraftKings' OWN closing price
  (ESPN), value at the close rose with the morning gap in every bucket (6%+ worse: -6.3%; 3-6%
  worse: -4.3%; 0-3% worse: -2.5%; 0-1% better: +0.3%; 1%+ better: +5.8%, t 3.2, n 20, 15
  positive; slope 0.40, t 12, n 3,863). Against the exchange's last trade, the 14 checkable rows
  of the 1%+ group averaged +8.2% (13 positive). Twenty rows is too few to bet on; it is the
  `lane:slow-line` paper test.
- **Best price at four NC books** (DK, FD, BetMGM, ESPN BET vs Pinnacle no-vig at the same line; one
  evening, 280 lines): cost 4.33% at two books, 3.91% at four; none at +2%.
- **NBA props at four books vs Pinnacle no-vig** (one evening, 688 prices): mean cost 6.5%; two at
  +4% against Pinnacle, neither against the other books' own no-vig average.
- **Opening lines** (ESPN's DraftKings open and close, 7,227 regular-season games: NBA and men's
  college basketball, 2025-26 and 2026-27 to Nov 30). Lines move a lot after opening (totals 2.0-2.7
  points on average, spreads 1.1-1.75), and after a 2+ point total move the game landed on the
  move's side of the opener 58-64% of the time: the early edge belongs to whoever knows the side.
  Betting every opener blindly cost 3-6% at the closing market. Betting the opener on recent form
  (each team's last-5 residual against the closing line, 5-point threshold, rules fixed before
  looking) beat the close in neither sport: college 2025-26 ran -5.5% to -7.6%. The Kalman ratings
  with the project's NBA / NCAAB figures (no fitting; EV bar 2%; model weights 0.15/0.20, 0.35 and
  raw; discovery Jan-Apr 2026, check Nov 2026) passed in no sport, market or weight. One cell was
  positive: college totals Jan-Apr 2026, +2.0% at the close (t 2.6, 256 bets) at the profile weight
  and +0.9% (t 2.5, 1,037 bets) at 0.35; the same rule ran -5.6% and -7.2% in Nov 2026, when
  carried-over ratings are stale. A last check, fixed before looking (design 3, Jan 1, 2027), failed
  too: December 2026 ran -2.2% (t -2.0, 103 bets) and -2.1% (t -3.5, 386 bets). Dropped.

Run on Dec 25, 2026 (`scripts/research/2026-12-25-nba-props/`; design written first):

- **NBA props, DraftKings' opening line** (453 games this season, 46,295 lines; trained on ESPN BET Dec 2023 - Nov 2025):
  the first positive result at regular prices. A model that predicts the open-to-close move picked 1,356 bets worth +5.9% at
  DraftKings' closing price (t 16) that returned +8.5% ±4.8; 107 of them checked against Kalshi before tip-off were worth
  +7.4% ±2.1. At closing prices the same information is worth nothing. Whether it survives to 8:20 AM is the paper test in
  `scripts/nba_props/` (gate fixed in advance); not a bet until that says proven.
- **NBA prop costs and rules of thumb** (269,000 lines): every over −9%, every under −3.4% to −4.2%. Overs when a regular
  teammate is out −8% to −9%, overs on a hot streak −4% to −9%, following the line move −5%. None of eleven rules passed.
- **The exchange price as fair price** (3,394 main lines, Nov 2 - Dec 24, 2026): right in every bucket (57.2% said, 57.3% won;
  74.3% and 73.1%; underdogs 39.5% and 39.9%).

## Forward testing

The only test that can't be overfit is the future. Paper-trade a strategy for a month by logging
every qualifying bet with `ledger add` (tag `--tags paper`) and recording closes; then `report`.
Promote it to real money only with positive CLV over 100+ bets.

**The standing record of every line.** A paper test of picks alone has no comparison group. Each
day, keep every scanned line, not only the picks: `python3 -m betlab kalshi lines --scans <the day's
scan files> --date YYYY-MM-DD` gives one compact document (the morning price against the exchange,
with `close`, `moved` and `res` to fill in from the book's own closing line once the games are
over). Stored one per day, it shows whether value at the close keeps rising with the morning gap,
which is the evidence the `lane:slow-line` test rests on.

**Line watch: how long a good-looking line lasts.** One look a day cannot tell a slow book from a slow
exchange. `python3 -m betlab watch snap --data <dir>` stores one snapshot of every DraftKings main line
against Kalshi; the scheduled job `.github/workflows/line-watch.yml` runs it every 15 minutes and keeps the
data on the `line-watch-data` branch. `watch close` fetches the exchange's last trade before the start for
each line that was at least 1% better than the sharp price, and `watch report --format md` says how often
such lines appear, how long they last, why they end (the book moved, the sharp price moved, the number
changed) and what they were worth at the final price, at first sight and 10+ minutes later. Each game
counts once; the verdict (collecting / proven / watch / stopped) uses the review's thresholds. Three things
to know when reading it: a line counts only from the snapshot in which it is within 5 points of the book's
own no-vig price (further off, a wrong match or a stale feed is likelier than a slow book), and one that
never is gets listed, not counted; a final price needs a trade made after the line was first seen and in the
last 3 hours before the start, so some lines have none; and a "Waiting" line means final prices have
stalled, which is a fault to report, not a result. Read
`REPORT.md` on the data branch (`git fetch origin line-watch-data && git show FETCH_HEAD:REPORT.md`) before
saying anything about beating a book on speed.
