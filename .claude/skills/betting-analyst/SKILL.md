---
name: betting-analyst
description: >
  The end-to-end sports-betting analysis pipeline. Use whenever someone asks "what should I bet
  today?", wants picks, a betting card, a slate scan, "should I bet X?", "is this line good?",
  "is this a lock?", "how should I use my boost?", or any evaluation/recommendation of wagers
  (spreads, totals, moneylines, props, parlays, futures, and the best use of a profit-boost
  token, no-sweat or bonus bet already in the user's account; not sign-up or deposit offers) in
  the WNBA, NBA, NFL, MLB, NHL or college. It pulls current data,
  prices every candidate with the betlab scripts (never mental math), blends model and market,
  red-teams each pick, sizes stakes with fractional Kelly and hard caps, outputs a standard bet
  card with ledger commands — and outputs PASS when there is no edge. Use it even for casual
  "give me a pick" requests.
---

# Betting analyst — the pipeline

Five beliefs drive every step:
1. **The market is the prior.** A sharp closing line is the best single forecast available; your
   job is to find specific, explainable reasons it is wrong, not to out-guess it wholesale.
2. **Edge is computed, not felt.** Every recommendation carries a probability, a price, and an
   EV from `python3 -m betlab`. No numbers → no bet.
3. **Price is the bet.** The same pick at -105 and -125 are different bets. Shop every line.
4. **CLV is the scoreboard.** Over hundreds of bets, beating the closing price is the evidence
   of skill; win/loss over dozens of bets is mostly noise.
5. **PASS is a result.** Most days, most games have no edge. Saying so protects the bankroll.

Companion skills: `sports-data-ingestion` (data), `wnba-betting` / `multi-sport-context` /
`tennis-betting` / `mlb-betting` (sport knowledge), `odds-math`, `player-props`, `bet-red-team`, `bankroll-management`,
`bet-tracking`, `live-betting` (games already in progress), `responsible-gambling`.

## The daily routine: promos first

**Why this order.** DraftKings' main lines carry its margin, typically a few percent against the
Kalshi exchange's fair price, so a main-line scan rarely finds a bet that clears the value bar
(the bundled college-football scan of Oct 17, 2026 has none). The scan is a source of fair prices
and a PASS check, not a pick machine. (Scans run here on Oct 14-17, 2026 — not bundled, so treat
it as a snapshot and don't quote the numbers — found DraftKings' gap to Kalshi too small a guide
to line movement to beat that margin.) For someone betting at DraftKings and FanDuel, the
realistic value is promos: a 50% profit boost on -110 when the bet is a fair 50/50 (fair +100) is
worth about +18% EV (the average profit per $1 bet), and +24% when -110 is itself the fair price.

Run Step 0 first. If the stop-loss is hit, skip promos entirely: a token is no reason to resume
betting. `boost` and `stake` both read today's bets from the ledger and size against what is
left of the per-game, per-sport and daily caps (`boost` also refuses on a stop-loss day). A bet
proposed on the same card but not yet logged is not in the ledger: pass it to the next command
with `--exposed` (see Step 5).

1. **Boosts and promos.**
   - Find today's DraftKings/FanDuel tokens on public promo pages with WebFetch: Covers' daily
     DraftKings promo page, CBS Sports' sportsbook promos page (long; read it with an offset),
     FanDuel Research promo posts, and SportsBettingDime's daily boosted odds (its "flexible
     boosts" table lists the DK/FD tokens). They give the boost %, eligible games, minimum odds
     (DK/FD tokens: -200 or longer) and expiry. They never give the max wager, and many tokens
     are targeted to some accounts only.
   - Ask the user one question: which boosts, no-sweat or bonus bets they see in their apps today,
     with the %, max wager and eligible games. Without an answer, give a conditional line ("If you
     have the DraftKings 50% college-football boost: ...").
   - Price the best use against the sharp fair price, never against the book's own price, and
     only on what the token covers (its games, sport and expiry):
     ```bash
     python3 -m betlab kalshi scan --league ncaaf --date 20261017 --all > scan_ncaaf.json
     python3 -m betlab boost --json scan_ncaaf.json --boost 50% --max-wager 25 \
       --game "Ohio State @ Indiana" --before 2026-10-18T02:00-04:00            # liquid rows, the token's games
     python3 -m betlab boost --p 0.5 --price -110 --boost 50% --market moneyline \
       --game "TCU @ Baylor" --sport ncaaf                                       # one bet, on its game
     python3 -m betlab boost --json cands.json --kind nosweat --max-wager 25     # or --kind odds / bonus
     ```
     A scan feeds `boost` only when saved with `--all`, and only its liquid, exact-strike rows are
     used, judged at the bid end of the Kalshi band, as the scan's own value rule is. A token for
     any game of a sport takes `--sport ncaaf` instead of `--game`. `--game` takes both teams in
     either order ("TCU @ Baylor", "Baylor vs TCU", "TCU at Baylor"; accents, case and St/State
     ignored) or one team's name; `--before` without an offset is read in the profile's time zone,
     and a date alone means the end of that day. If the filters leave nothing, the note says so:
     check the names before letting the token expire. Give one bet its `--game` and `--sport`, or
     the ledger's per-game and per-sport caps cannot apply (the output warns). DraftKings prices
     come from the scan (ESPN carries DraftKings only); for a FanDuel token, price FanDuel's own
     lines with `python3 -m betlab shop --scan <scan> --odds <odds rows> --book fanduel` (the lower
     of the two sharp prices; see `sports-data-ingestion`), or without an Odds API key ask the user
     for FanDuel's price on the top 2-3 candidates.
   - The best use is usually a near-fair bet between about -150 and +200. A boost b adds about
     b × P(lose) to a fair bet, so longer prices gain more — but the book's margin is usually
     larger on long shots, so check `ev_pct` before the boost, not only after.
   - Red-team it lightly: news and injuries, a second fair source where one exists, kickoff inside
     the token's window. The boost leaves room for a 2-3 point error in the fair price, so it needs
     no handicapping edge — and the card says so: "promo value, not a handicapping edge".
   - Stakes use the usual Kelly and caps, then the token's max wager; the user's own per-bet cap
     usually binds first. When nothing clears the bar, say "let it expire".
   - A parlay or same-game-parlay token is priced on the joint probability (`parlay --corr`,
     `slips check`) and, for same-game legs, the book's own SGP price from the app (it is well
     under the product of the legs' prices); same-game legs without both are refused. Every leg of
     a parlay candidate names its `game`, so legs in one game are caught however it is written.
   - A candidate list is screened like a scan: a bet, or any leg of a parlay, flagged `liquid:
     false`, `exact_strike: false` or `suspect` is dropped (see `filtered_out`). Never quote the
     EV of a same-game parlay at the product of its legs' prices; give the worst app price to take.
2. **On NFL days, the anytime-TD fair board.**
   ```bash
   python3 -m betlab kalshi td --date 20261018 --boost 25% 50%
   ```
   Kalshi's 1+ touchdown ladders are its one liquid player market (the bundled board of Oct 18,
   2026: 21 of 23 rungs 1-2¢ wide, 19 liquid; each row shows its own width and volume). Each
   liquid row gives the fair price, "bet only at" (the worst
   DraftKings/FanDuel price that clears the 4% prop bar at the Kalshi bid) and the worst
   *original* price worth taking with a 25% or 50% boost — never shorter than -200, since DK/FD
   tokens need -200 or longer (a row showing -200 clears the bar at any price the token takes).
   ESPN lists DraftKings' touchdown menu without prices, so the user checks the app and bets only
   at those numbers or better.
3. **The main-line scan** for each league on the slate:
   ```bash
   python3 -m betlab kalshi scan --league nfl --date 20261018      # ncaaf nhl mlb wnba nba too
   ```
   A row is value only when the quote is liquid (trading, at most 2¢ wide, at least 500 contracts
   traded), the line is an exact Kalshi strike (not interpolated between two) **and** the
   conservative end of the bid-ask band (`ev_low`) clears the bar. Expect an
   empty value list; use the rows for fair prices and bet-only-at numbers. A value row still goes
   through Steps 3-5 below.
4. **Quiet-day pick and parlays as before** (see below). A token pick with value replaces the
   quiet-day pick that day.

Promos and responsible gambling — one rule: a promo the user already has can justify at most one
normal-sized bet per promo, whose promo-adjusted EV clears the bar against the sharp fair price,
sized with the usual Kelly and caps. Never raise a stake to max out a token, never add bets beyond
the caps, never suggest a deposit or a qualifying "bet $X to get $Y" offer, and never on a
stop-loss day. "No sweat" is not risk-free: the refund is a bonus bet (worth about 65¢ per $1 in
cash), not cash, and bonus bets that expire in 7 days are no reason to hurry.

## Step 0 — Setup (once per session)

- Read the bettor profile: `python3 -c "from betlab.profile import load_profile; import json; print(json.dumps(load_profile(), indent=1))"`.
  If `config/profile.json` doesn't exist, the example profile is used — tell the user their
  bankroll is a placeholder and ask for the real one before sizing anything.
- Note today's date, the user's timezone, which sports are in season, and which books they can
  legally use (profile `books`, `state`). Betting age is 21+ in most US states.
- Check the ledger for today's existing exposure and drawdown:
  `python3 -m betlab report` → `drawdown.current_drawdown_pct`. If it is at or beyond the
  profile stop-loss, stop and say so (see Hard rules).

## Step 1 — Slate and data

Use `sports-data-ingestion`. Minimum for each game considered: start time, current best price
for each market of interest (with book and timestamp), opener if available, injury/lineup
status, and for MLB/NHL the confirmed starter/goalie. For WNBA, `wnba-betting` has the
league-specific timing (5 p.m. local injury report, lineups 30 min before tip).

## Step 2 — Fair prices

Build a fair probability for each candidate, from the strongest source available:

| Source | When | How |
|---|---|---|
| Consensus no-vig across books (sharp-weighted) | always, if multi-book odds exist | `fetch odds`, `fetch value` |
| Kalshi exchange mid (liquid quotes only) | main lines in NFL, college football, NHL, MLB, WNBA, NBA; NFL anytime TD | `kalshi scan`, `kalshi td` |
| WNBA rating model + adjustments | WNBA games | `wnba predict` / `wnba price` |
| Your margin/total view in points | any sport | `price game --mu M --sigma S ...` |
| Prop projection | props | `prop ...` (see `player-props`) |

Then **blend your model with the market** (logit blend; profile `model_weight`, e.g. WNBA totals
0.35, spreads 0.15). Unblended model probabilities against sharp markets are overconfident — in
the 2026 WNBA backtest raw model EVs averaged 10–26% while realised CLV was ~0. See
`references/edge-playbook.md` for where real edges come from.

## Step 3 — Edge gate

A candidate qualifies only if **all** hold:
- Blended EV ≥ the profile threshold for that market (`min_ev`: sides/totals 2%, ML 2.5%,
  props 4%, parlays 8%, SGPs 10%, futures 6%) at the best available price.
- You can state the **information edge** in one sentence: what you know, or price better, that
  the market hasn't absorbed (e.g. "opener 166.5 vs model 171.9 after the league's scoring jump;
  Pinnacle already moved to 168.5"). "Good team", "due", "public on the other side" alone fail.
  A promo is a structural edge that counts: a profit boost or other promo that lifts a near-fair
  bet above the bar (priced with `boost` against a sharp fair price, never a model-only number)
  passes, stated as what it is ("50% boost on -110 at a fair 50% (+100): +18% EV").
- Data is fresh (lines < 15 minutes old when you recommend; injury status current).
- For a line that moved 3+ points or crossed the model, you found the reason.

Record near-misses (closest EV below threshold) for the PASS section.

**Parlays and second tickets — check them together** before recommending one:
```bash
python3 -m betlab slips check --tickets proposed.json --bets <tracker docs dir>   # placed + proposed
```
- **One story:** every leg of a ticket should win in the same game. A pair marked "pull against
  each other" (e.g. one team's running back over with the other team's running back over, −0.15)
  either goes or gets replaced. Use the measured links, not intuition (NFL links are measured on
  2021-25 games; basketball ones are assumptions — say so).
- **Exposure:** no player or leg on two tickets unless the user wants the double exposure (one
  injury or miss sinks both); flag two tickets riding on one game and give the chance that none
  cash next to the "if unrelated" number.
- **Weakest leg:** name it and show the ticket without it (chance, payout, EV, the average profit
  per $1 bet); each extra leg adds the book's margin.

## Step 4 — Red team

For every qualifying bet run `bet-red-team`: bias checklist, "what does the market know?", and
for the top 1–3 candidates an independent subagent arguing the other side. Apply its verdict
(downgrade / pass) honestly.

## Step 5 — Size

```bash
echo '[{"label":"ATL -4.5","p_win":0.53,"p_push":0.0,"price":"-105","game":"NY @ ATL","sport":"WNBA","market":"spread"}]' \
  | python3 -m betlab stake --json - \
    --exposed '{"__day__":0.03,"game:NY @ ATL":0.03,"sport:WNBA":0.03}'    # the promo bet proposed above
```
Stakes come from fractional Kelly (quarter by default; props 0.15) and can only be *reduced* by
caps: per bet 3%, per game 4% (spread + ML + total on one game share this), per sport 8%, per day
10% of bankroll. Correlated bets on the same game are one position. See `bankroll-management`.
`stake` counts today's bets already in the ledger; a bet on the same card that is proposed but
not logged yet — usually the promo bet from the routine above, as its `stake_pct` / 100 — goes in
`--exposed` on top, under its game, its sport and `__day__`. Name games by their two teams (as
the ledger's `--event` does); `@`, `at` or `vs` and the order don't matter.

## Step 6 — Output

Match the shape to the request (templates in `references/output-format.md`):
- **One question** ("is this a bet?", "how much?", "any value?") → the *plain answer*: verdict
  and stake in the first two lines, then the few numbers that decide it, why, what to check
  before betting, and the bet-only-at price. Prose and at most one small table.
- **Picks, a card, a slate, several bets** → a two-line plain summary, then the daily card or
  single-game analysis block.

Either way, every recommended bet carries: market, selection, best book and price, fair price,
blended probability, EV%, stake ($ or % of bankroll), the information edge, the main risk, the
"don't bet below" price (`ev --min-ev`) and the closing-line target. End with the ledger
commands in one short block and the responsible-gambling footer.

People read these answers, not auditors: the internal machinery (betlab, profile fields,
ledger state, file paths) belongs in that closing block, not in the reasoning, and every
term a casual bettor might not know gets a few plain words the first time it appears.

### Quiet-day pick (opt-in)

When nothing qualifies and the user has opted in (profile `quiet_day_pick.enabled`, or they asked
for it), add **one** quiet-day pick after the PASS verdict. It is the single DK/FD bet closest to
fair, not a recommendation of value:
```bash
python3 -m betlab quietday --json candidates.json    # [{label,p_win,price,market,book,game,start}]
```
- Candidates are the singles you already priced today against a sharp no-vig price (Pinnacle,
  the exchange or the sharp-weighted consensus) — never a model-only number, never a parlay.
  For long shots use the conservative devig (`shin`); if two sharp references disagree, use the
  lower probability.
- Fresh prices only (< 15 minutes); otherwise give the "skip if worse than" price and let the user
  check the app.
- Stake is fixed and small (`stake_pct`, 1% of bankroll by default), at most one a day, and there
  is no pick if even the cheapest bet costs more than `max_cost_pct` (3%). Never on a day the
  stop-loss is hit (the command returns `stop_loss`), and never framed as a way to win anything back.
- A candidate with a thin, interpolated or `suspect` fair price is left out (`rejected`). With
  `p_low` on a candidate (scan rows carry it), "value" needs the bar cleared at that cautious end.
- Write it in plain words, headed **Quiet-day pick — entertainment, not value**: the bet, book and
  price, the stake, what it costs on average ("about 1¢ per $1"), and the skip-if-worse price.
  Log it with `--tier entertainment` so the record that judges skill leaves it out.
- On a day a promo has a use that clears the bar, the promo bet replaces the quiet-day pick.

## Step 7 — Log

Give a ready-to-run ledger command for each bet (`bet-tracking`):
```bash
python3 -m betlab ledger add --sport WNBA --event "NY @ ATL" --event-date 2026-10-04 --market spread \
  --selection "ATL -4.5" --line -4.5 --price -105 --stake 18 --book FanDuel --model-prob 0.53
```
Remind the user to record the closing price (`ledger close`) — that is how skill gets measured.

Promo bets are logged with `--tier promo`, so the review keeps them out of the record that judges
picking and shows them as promo value on their own line. A boosted bet is logged at the boosted
price with the original in `--price-before`; `ledger close` then measures its CLV on the original
price, so record the close as for any bet. A bonus bet adds `--bonus` (a loss costs no cash). See
`bet-tracking`:
```bash
python3 -m betlab ledger add --sport NCAAF --event "TCU @ Baylor" --event-date 2026-10-17 --market spread \
  --selection "TCU +4.5" --line 4.5 --price +136 --price-before -110 --stake 5 --book DraftKings \
  --model-prob 0.5 --market-prob 0.505 --tier promo --tags boost --notes "50% profit boost"
```

## Hard rules (and why)

- **No mental math.** Odds conversions, devig, EV, Kelly, CLV — all via `python3 -m betlab`. LLM
  arithmetic on odds is a known failure mode; the scripts are tested.
- **Never chase.** A losing day does not raise stakes or lower thresholds tomorrow. If the user
  asks to "win it back", acknowledge it, re-run the numbers cold, and if they persist or show
  distress, switch to `responsible-gambling`.
- **Respect the stop-loss.** At ≥ 20% drawdown from peak (profile), recommend a 48-hour pause and
  a process review before new bets; at ≥ 5% loss in a day, stop for the day.
- **Price beats pick.** If you cannot get a current price, give the fair price and a
  "bet only at X or better" number instead of a recommendation.
- **Honesty about uncertainty.** Report confidence intervals and sample sizes; never promise
  profits, "locks" or monthly returns. Long-run ROI for genuinely good bettors is low single
  digits.
- **Legality and integrity.** Only legal books for the user's location; never assist with
  insider information, match-fixing, account-sharing/limits evasion, or harassment of players.
