---
name: bet-tracking
description: >
  Log, settle and review bets with an append-only, tamper-evident ledger: record each wager
  (price, line, book, stake, your probability), capture closing lines for CLV, settle results
  (win/loss/push/void/half), and produce honest performance reviews — ROI with confidence
  intervals, CLV significance, calibration and Brier skill vs the market, drawdown, losing
  streaks, tilt detection, by sport/market/book/month. Use whenever the user places or settles a
  bet, pastes a bet slip or history, asks "how am I doing?", "am I actually good or lucky?", wants
  a weekly/monthly review, or asks whether to change their unit size.
---

# Bet tracking

Without a log you are guessing; with results-only tracking you are still mostly guessing.
Closing-line value is the fast, honest signal — so every bet gets its closing price recorded.

## Ledger commands

Ledger path comes from the profile (`data/ledger/bets.jsonl`, gitignored); override with
`--ledger PATH`.

```bash
# place (side "over"/"under" is inferred from the selection text)
python3 -m betlab ledger add --sport WNBA --event "NY @ ATL" --event-date 2026-10-04 \
  --market total --selection "Over 168.5" --line 168.5 --price -108 --stake 19 \
  --book FanDuel --model-prob 0.556 --market-prob 0.50 --tier B --notes "opener lag"

# closing line (same number -> price CLV; moved number -> points CLV + model-based CLV EV)
python3 -m betlab ledger close  --bet-id <id> --close-price -115 --close-other -105 --close-line 170.5

# settle (win | loss | push | void | half_win | half_loss)
python3 -m betlab ledger settle --bet-id <id> --result win
python3 -m betlab ledger settle --bet-id <id> --result push --correction "stat correction"   # re-grade
python3 -m betlab ledger void   --bet-id <id> --reason "postponed"

python3 -m betlab ledger list --status open
python3 -m betlab ledger verify          # detects edited / deleted / reordered events
```
Markets: `spread total moneyline team_total prop future parlay sgp teaser period_spread
period_total period_moneyline series other`. Market values are validated; prices accept American
or decimal; settling twice is refused without a correction reason.

**Closing lines**: record the closing price of *your* side and the *other* side (for devig) and
the closing number. Get it from ESPN (`fetch espn-summary` → `odds[0].close`), the book, or an
odds screen right before start. Pinnacle or consensus closes are better than the book you used.
The sharp close is also available the morning after, from Kalshi's public trade history: the
last trade before the start, one ticker per leg (`TICKER:no` for the NO side, e.g. an under;
several tickers multiply, fine for legs in different games):
```bash
python3 -m betlab kalshi close --ticker KXNBAGAME-26NOV14BKNMEM-MEM --before 2026-11-15T01:00Z
# -> p_close 0.63, fair_decimal 1.5873, other_decimal 2.7027: pass the two decimals to ledger close
python3 -m betlab ledger close --bet-id <id> --close-price 1.5873 --close-other 2.7027
```

**Practice record**: to judge the picks whether or not they were placed, log every daily pick
to a separate ledger (`--ledger data/ledger/practice.jsonl`, same commands, same tiers), record
its Kalshi close the next morning and settle it; `betlab report --ledger
data/ledger/practice.jsonl` then gives the record, promo value and CLV of the advice itself.
It never touches the bankroll or the real ledger.

## Advice review: the feedback loop

`betlab report` judges picking and leaves promo and entertainment bets out. `betlab review` judges
the **advice**: every pick in the practice ledger, promos included, by **lane** (the kind of pick:
`single-boost`, `parlay-boost`, `sgp-boost`, `value`, `fun`, `fun-parlay`, or a `lane:<name>` tag
for a paper test).

```bash
python3 -m betlab review --format md      # lanes, gates, last 7 / 30 days
python3 -m betlab review --format card    # the scorecard document for the Today's Bet page
```
The card also carries `risk`, from the real ledger and the profile: the per-bet, per-game and daily
limits in dollars, what is staked and lost today, the fall from the bankroll's peak next to the
drawdown stop, and any stop-loss in force. The page shows it as "Risk limits"; say it in plain
words when the user asks how much to bet or whether to keep betting.
Each lane is measured three ways:
- **results against the claim** — profit next to the profit the logged probabilities promised
  (`z`), wins next to the wins they imply (`z_wins`);
- **the closing price** — `ev_close`, what the pick was worth at the price paid (boost included)
  at the sharp close, and `clv_before`, the same on the price before the boost. Boosted bets
  should show `ev_close` near the boost's value and `clv_before` near minus the book's margin: the
  edge is the promo, not the pick;
- **a gate**, fixed in advance: `collecting` until 30 closing prices; `proven` when their mean
  clears +2% with t ≥ 2; `watch` when it is under +2%, or results run 2 SD under the claim over 40+
  picks; `stopped` when the closes say the edge is negative (t ≤ −1) or wins fall 2.5 SD short of
  the claimed chances. A lane with no closing prices (same-game parlays) is judged on results and
  needs 100 picks. Fun lanes are measured, never gated.

To keep it honest: log **every** pick on the card to the practice ledger with its fair
probability in `--market-prob` — a same-game parlay at its "bet only at" threshold with
`--tags conditional`, fun parlays too; alternatives for a token already used are not picks. A
stopped lane is not recommended. A new idea runs as a paper lane (`--tags paper lane:<name>`)
until its gate says proven. Never move a threshold because of a good or bad week.

**Quiet-day picks** (`betting-analyst`, no edge by design) are logged with `--tier entertainment`.
The review keeps them out of the record that judges skill (ROI, CLV, calibration, verdict) and
shows them on their own line; drawdown and the stop-loss still count them, because the money is
real.

**Promo bets** (profit-boost tokens, odds boosts, no-sweat and bonus bets, `betting-analyst`) are
logged with `--tier promo`. Their edge is the promo — a 50% boost on -110 at a fair 50% (+100) is
worth about +18% a bet — so the review keeps them out of the record that judges picking (ROI, CLV,
calibration, verdict) and shows them as promo value on their own line; drawdown, the stop-loss
and today's exposure still count them. Give the sharp fair probability (e.g. the Kalshi mid) as
`--market-prob`.
- **Boosted bet**: log it at the **boosted** price, which is what pays out, with the original
  price in `--price-before` (the tier is then promo). `ledger close` measures its CLV on the
  original price — the boost is promo value, not a better read of the game — so record the close
  as for any bet:
  ```bash
  python3 -m betlab ledger add --sport NCAAF --event "TCU @ Baylor" --event-date 2026-10-17 \
    --market spread --selection "TCU +4.5" --line 4.5 --price +136 --price-before -110 --stake 5 \
    --book DraftKings --model-prob 0.5 --market-prob 0.505 --tier promo --tags boost \
    --notes "50% profit boost"
  python3 -m betlab ledger close --bet-id <id> --close-price -118 --close-other -102
  ```
- **No-sweat bet**: log it at its price with `--tier promo --tags nosweat` and the refund cap in
  the notes. A loss is a real cash loss; the refund arrives as a bonus bet, logged on its own
  when it is used.
- **Bonus bet**: add `--bonus` (tier promo). The stake was never cash, so a loss records $0 and a
  win records the winnings only; the review leaves bonus stakes out of the money staked and
  bonus winnings out of the ROI (they show in P&L and as `bonus_pnl`).

## Reviews

```bash
python3 -m betlab report --format md          # human-readable
python3 -m betlab report                      # full JSON (by sport, market, book, tier, month)
python3 -m betlab report --bankroll 1000      # drawdown % vs a starting bankroll
```
Read them in this order:
1. **Sample size.** < 50 settled bets: nothing about skill can be concluded — say so.
2. **CLV** (`clv_test`): mean, t-stat, share positive. Positive and t > 2 = the process beats the
   market; results will follow with volume. Negative and t < −2 = the market is ahead of you —
   cut stakes and review timing/inputs.
3. **ROI with its 95% CI** (bootstrap). If the CI spans 0, results are consistent with no edge.
   `bets_needed_to_confirm_current_roi` shows how far away proof is.
4. **Calibration**: are your 55% bets winning ~55%? Brier *skill vs market* > 0 means your
   probabilities beat the devigged market's on the same bets — the `n_market` bets with a closing
   or `--market-prob` probability. Compare `brier_model_on_market_bets` with `brier_market` (same
   bets); `brier_model` covers every bet. A close at a different number (the line moved) prices a
   different bet, so those bets use the `--market-prob` from placement. Raw Brier ≈ 0.25 is normal
   for coin-flip bets and means nothing alone.
5. **Risk**: max drawdown, current drawdown vs the stop-loss, longest losing streak.
6. **Tilt**: average stake after losing days vs winning days; ratio > 1.25 is flagged.
7. **Segments** (sport/market/book): only act on a segment with ≥ 100 bets *and* a CLV signal;
   otherwise it's noise.

The report ends with a `verdict` line — quote it, then explain it in plain words.

## Post-mortems after every slate

When a slate settles, review every leg (won or lost) and update the tracker:
```bash
python3 -m betlab postmortem --bets <tracker docs dir> --out <patch dir>   # then push the patches
```
Each lost leg gets the chance we gave it and tags from the box score and closing line — *expected
loss* (long shot), *upset* (70%+), *near miss*, *game script* (the game beat the spread/total the
other way), *volume* (not his usual carries/targets/attempts), *TDs went elsewhere*, *shared* (same
leg/player lost another ticket), *same player twice*, *conflict* (pulled against a leg on its own
ticket), *only miss*. The summary checks calibration by chance bucket with its ± range and turns
tag counts into lessons. Act at once on structural ones (shared, same player twice, conflict);
treat result-based ones (upsets, game script, volume) as hypotheses until a few hundred legs
back them — one bad night is not a rule.

## Importing a history

Map the user's spreadsheet columns to `ledger add` flags and loop (keep `--price` exactly as
quoted, add `--event-date`), then settle each bet. Don't invent closing lines you don't have —
leave CLV empty rather than guessing.

## Monthly routine

1. `report` → summary for the month and all-time; `postmortem` → calibration by chance bucket and
   the lessons (are our 80% legs winning about 80%?).
2. Update bankroll in `config/profile.json` (stakes are proportional; never raise units after a
   good month beyond what the new bankroll implies).
3. Drop or shrink markets with ≥ 100 bets and negative CLV; keep markets with positive CLV even if
   ROI is temporarily negative.
4. Re-check model weights: raise a market's `model_weight` only when your CLV there is
   significantly positive.
