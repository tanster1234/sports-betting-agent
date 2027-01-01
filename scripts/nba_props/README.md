# NBA props paper test

DraftKings' first line for an NBA player tends to sit a little off, usually too high, and drifts back by game time. A model
that predicts that drift from public information made picks that were worth about +6% at the closing price when bet at the
opening price (this season, 1,356 bets; see `scripts/research/2026-12-25-nba-props/`). What is not known is how much of that is left
at the prices a person sees at about 8:20 AM ET. This test measures it, on paper, one look a day.

**Nothing here is a bet until the gate says proven.** The gate was fixed on Dec 25, 2026, before the first pick (`GATE` in `lines.py`):

- `collecting` until 100 picks with a closing price over at least 7 days;
- `proven` when they average +2% or better at DraftKings' own closing price (corrected for its lean toward overs) with t ≥ 2,
  and the results themselves are not two standard errors below zero;
- `stopped` when that average is zero or worse, or 200 picks still show no signal (t < 1); `watch` in between.

Rules of the test, also fixed: one look a day; every DraftKings main line up at that moment for the day's games; the model's
best line per player when it is worth 2% or more at DraftKings' price; every such pick counts, 1 unit each; void if the
player does not play.

## Daily run

```bash
PY=data/nba/venv/bin/python; D=scripts/nba_props/daily.py
$PY $D update                 # last night's games: closing lines and box scores (seconds)
$PY $D grade                  # fill in yesterday's picks
$PY $D picks                  # today's lines now -> data/nba/paper/<date>.json (about 30 seconds)
$PY $D fanduel --credits 8    # optional: FanDuel's price on the busiest games (The Odds API, 1 credit per market per game)
$PY $D report                 # running totals and the gate
$PY $D card                   # the day's picks for the Today's Bet page (`propsTest` in the day's document)
```

`data/nba/` is gitignored. Keep `data/nba/paper/*.json` backed up: each file is one day of the test and cannot be rebuilt.
Everything else can.

## Setting up a fresh machine (about 3 minutes)

```bash
python3 -m venv data/nba/venv
data/nba/venv/bin/pip install numpy==2.4.6 scipy==1.17.1 scikit-learn==1.9.1 pyarrow==27.0.0
git clone --filter=blob:none --no-checkout --depth 1 https://github.com/sportsdataverse/hoopr-nba-data /home/user/sportsdataverse/hoopr-nba-data
cd /home/user/sportsdataverse/hoopr-nba-data
git sparse-checkout set --no-cone '/nba/player_box/parquet/player_box_202[3-7].parquet' \
    '/nba/schedules/parquet/nba_schedule_202[4-7].parquet' '/nba/betting_lines/closing_lines_odds_api.parquet'
git checkout
```

Then run `update` from the repo root: it downloads the prop lines of about 3,200 past games from ESPN (politely, 5 at a time) and
any box scores the archive does not have yet. `NBA_BOX_DIR` points to the archive if it lives elsewhere; never list that
repository with sizes (`git ls-tree -l`), which downloads every file.

## How a pick is made

1. **Data known before the game**: the player's minutes and rates at three speeds, his last 20 games, what the opponent allows
   his position, pace, rest, home, the game's spread and total, regular teammates who missed the last game, his other lines
   today, his closing lines in earlier games, and how the rest of the slate is priced.
2. **Model** (`model.py`): boosted trees fitted on about 240,000 past opening lines to predict how far the fair chance at the
   close sat from the chance the opener implied. Refitted daily on everything before today.
3. **Value** = that chance × the price − 1, at the price on the screen.

`tests/test_nba_props.py` covers reading the feed, the grading arithmetic, the gate, and that a day's inputs are the same
whether or not later games are in the data.

## Limits

- Lines posted after the look are missed (on Dec 16, 43% of the single-market lines were up at 8:20 AM).
- The closing price is DraftKings' own. A sample of 107 picks also held up at Kalshi's price before tip-off (+7.4% ±2.1).
- Books limit accounts that win at props. An edge here is small and may not last.
