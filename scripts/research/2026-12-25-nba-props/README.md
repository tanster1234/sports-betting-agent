# NBA player props: is there an edge? (run Dec 25, 2026)

A record of what was run, not maintained tools: no tests, and the data is not bundled. The maintained version is
`scripts/nba_props/`. `DESIGN.txt` holds the plan written before any result, the choices made on the older seasons before
this season was touched, and the note that the second model was designed after the first result was known.

**Data.** ESPN's public odds feed keeps every prop of a finished game with its opening and closing line and price:
ESPN BET from Dec 2023 to Nov 2025 (2,596 games with lines, 222,749 closing lines), DraftKings from Oct 20 to Dec 23, 2026 (453
games, 46,295 lines). Results from the sportsdataverse box scores. A bet counts only if the player played. Errors are
clustered by game; "±" is a 95% range. All numbers are per $1 at the listed price.

| Question | Answer |
|---|---|
| What do props cost? | DraftKings keeps 6.7% across the two sides. Every over at the open −9.3% ±1.5, every under −3.4% ±1.5 (ESPN BET: −9.2% and −4.2%). Overs are the overpriced side, most of all on rebounds, steals and blocks; at DraftKings this season assists and threes cost the same on both sides. |
| Is the closing price right? | Close, but it leans 1-2 points toward overs in every season (slope 0.93; largest for steals and reb+ast). |
| First model (fixed in advance): logistic, +4% bar, DraftKings' openers | 487 bets, **+9.1% ±7.8** (t 2.3). Worth +0.3% at DraftKings' raw close, +1.8% (t 2.5) once the over lean is taken out. |
| Same model at closing prices | About zero in every season. The edge is in the opening line only. |
| Second model: learn the open-to-close move instead of wins and losses, 2% bar | 1,356 bets, **+8.5% ±4.8**, worth **+5.9%** at the corrected close (t 16). Trained on the older seasons only: +11.0% ±5.2, +5.9%. 4% bar: 488 bets, +17.7% ±8.0, +8.4%. |
| By month | Oct +11.8%, Nov +5.2%, Dec +10.8%; at the close +4.8%, +5.8%, +6.7%. 71% of days ahead; worst fall 10.7 bets. |
| Attacks | Player information shuffled: 88 bets, +0.4% at the close (nothing, as it should be). Only the over lean: no bets. No slate context +5.0%; no earlier closing lines +5.6%; no opponent inputs +5.5%; DraftKings' first five weeks only +5.3% on the rest. |
| A second market | 107 picks since Nov 20 with a Kalshi quote before tip-off: **+7.4% ±2.1** at Kalshi's middle price, +5.9% at the cautious end of its quote, +8.4% at DraftKings' corrected close. |
| Do matchups help? | A little: opponent and style inputs improved the model in all six out-of-sample checks (t 0.3 to 1.7 each). |
| What the picks are | 96% unders, three quarters of them rebounds or rebounds + assists, on lines about 14% above the player's long-run average and above where his last line closed. |
| Rules of thumb | None passed in both datasets. Over when a regular teammate is out: −9.1% and −7.6% at the close. Over after beating the line in 8+ of 10: −7.2% and −3.7%. Under when the line is 15%+ above his average: −0.3% and −1.6%. Over against a soft defense for that stat: −6.9% and −7.1%. Following a line move at the close: −5.4% and −5.0%. |

**The open question is timing.** On Dec 16, the one morning with saved prices, 43% of the day's single-market lines were up at
8:20 AM ET and 91% of those still had the opening number. Picks at the 2% bar that were up were worth +6.7% at the opening
price, +4.3% at DraftKings' 8:20 AM price and +6.0% at the better of DraftKings and FanDuel (16 picks). Run on the 8:20 AM
prices themselves, the model made 11 picks across the two books, worth +4.9% ±5.5. The paper test measures this every morning.

**The main-line audit** (`main_line_calibration.py`): 3,394 exchange prices on moneylines, spreads and totals since Nov 2 against
final scores. Said 50.9% / won 52.0%, 57.2 / 57.3, 62.6 / 61.9, 67.4 / 68.6, 74.3 / 73.1, 84.6 / 84.9; underdogs said 39.5%,
won 39.9%. The fair prices behind the daily picks are sound. DraftKings' own no-vig price is just as accurate (log-loss 0.6628
against 0.6625), which is why regular main lines offer nothing.

| Script | What it did |
|---|---|
| `fetch.py`, `lines.py`, `gl.py`, `common.py`, `stats.py` | download the lines, pair the sides, join results |
| `q1.py` | cost and accuracy of the prices |
| `feats.py`, `table.py`, `table2.py` | what was known before each game |
| `mdl.py`, `pick.py`, `prim.py`, `showp.py` | the first model: settings on older seasons, then this season |
| `mc.py`, `pickc.py`, `runc.py`, `showc.py` | the second model |
| `brk1.py`, `brk2.py`, `attack.py`, `picks.py`, `why.py` | trying to break it |
| `rules.py`, `match.py` | rules of thumb, matchups |
| `kpicks.py`, `kall.py`, `kshow.py` | the Kalshi check |
