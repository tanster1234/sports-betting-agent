---
name: sports-data-ingestion
description: >
  Fetch current, timestamped betting inputs before any analysis: schedules and scores (ESPN API,
  no key), injury reports, opening vs current lines, multi-book odds and player props (The Odds
  API, incl. Pinnacle and Kalshi/Polymarket), free Kalshi exchange prices (public API, no key),
  best-price line shopping, consensus no-vig prices
  and +EV value scans — with WebSearch/WebFetch fallbacks when APIs are blocked. Use whenever an
  answer depends on today's games, lines, injuries, lineups, weather, starting pitchers or goalies,
  for any sport including WNBA, and whenever the user asks "what are the odds/lines for...".
---

# Sports data ingestion

Bad inputs are the most common reason a "good" bet is bad. Get data in this order, timestamp
everything, and never act on a stale price.

## 1. Schedule, scores, and posted lines (ESPN — free, no key)

```bash
python3 -m betlab fetch espn-scoreboard --league wnba --date 20261004
python3 -m betlab fetch espn-summary --league wnba --event 401918030     # box score + pickcenter
python3 -m betlab fetch espn-injuries --league wnba
```
Leagues: `wnba nba ncaab wncaab nfl ncaaf mlb nhl`. Odds come from ESPN's current provider
(DraftKings in 2026) with **open and close/current** spread, total and moneyline. ESPN's `spread`
is from the **home** team's perspective. The parser also handles the 2024 ESPN BET schema.

What ESPN does and doesn't have (checked 2026-10-17):
- **DraftKings only.** Pregame, the only odds provider is DraftKings (id 100): main moneyline,
  spread and total with the opener. FanDuel, Pinnacle and every other provider id return 404, so
  there is no second book. During a game a "DraftKings - Live Odds" item (id 200) appears; it has
  no timestamp and lagged the exchange, so confirm any live price in the app.
- **Props have lines, not prices.** The core API's `propBets`
  (`sports.core.api.espn.com/v2/sports/football/leagues/nfl/events/{id}/competitions/{id}/odds/100/propBets`)
  lists DraftKings' player props, alternate lines, team totals and period lines — the lines only,
  never a price, and some lines are days old. Use it as a menu of what to look up in the app.
- **No college props.** College football `propBets` returns 404.

## 2. Kalshi exchange — sharp prices, free (public API, no key)

```bash
python3 -m betlab kalshi scan --league ncaaf --date 20261017      # DraftKings main lines vs Kalshi fair
python3 -m betlab kalshi td --date 20261018 --boost 25% 50%       # NFL anytime-TD fair board
```
Kalshi is an exchange: each market is a yes/no contract paying $1, quoted as a bid and an
ask in dollars, so a tight mid is close to a no-vig probability. API:
`https://api.elections.kalshi.com/trade-api/v2` (`/markets`, `/events`). It throttles anonymous
clients, so `betlab kalshi` waits at least 2 s between calls and backs off on HTTP 429 and server
errors; keep any hand-written calls just as slow.

- **Series.** Game level, for `NFL NCAAF NHL MLB WNBA NBA`: `KX<LEAGUE>GAME` (moneyline),
  `KX<LEAGUE>SPREAD` ("wins by over N" ladder), `KX<LEAGUE>TOTAL` ("over N" ladder), e.g.
  `KXNCAAFSPREAD`. NFL players: `KXNFLTD` (touchdowns 1+/2+/3+; the 1+ rung is anytime TD),
  `KXNFLFIRSTTD`, yardage and receptions ladders (`KXNFLRECYDS`, `KXNFLRSHYDS`, `KXNFLPASSYDS`,
  `KXNFLREC`). Also team totals (`KX<LEAGUE>TEAMTOTAL`), halves and quarters (`KXNFL1HSPREAD`...),
  `KXNHLGOAL`, `KXMLBRFI` and MLB first-five series.
- **Matching games.** Match an ESPN game to a Kalshi event by both team names (accents and
  abbreviations normalised: ESPN "San José State" = Kalshi "San Jose St.") and the event's time
  within ±36 h of kickoff — **never filter by the ticker's date code**, which can differ from the
  game date (`KXNCAAFGAME-26OCT16TCUBAY` kicked off Oct 17, 23:00 UTC). A name that fits only in
  part ("Kansas" inside "Kansas State") counts only when the ticker carries one of ESPN's
  abbreviations (`FSUMIA` for "Miami (FL)"), so "Kansas vs Oklahoma" is never Kansas St @
  Oklahoma St. Each event serves one game: the best name fit wins, then the date code, then the
  start nearest kickoff. Kalshi's event time is about the start plus 3 hours; MLB tickers also
  carry the Eastern start (`26JUL041835` = 6:35 PM), which keeps the two games of a doubleheader
  apart. The TD board counts a betting day to 4 AM Eastern (Monday Night Football stays on Monday).
- **Liquidity** (a sweep run here on Oct 17, 2026; not bundled, so a snapshot to check, not
  numbers to quote). Usually liquid: NFL moneylines and the main spread/total strikes, the big
  college games, and NFL anytime-TD 1+ rungs (in the bundled TD board of Oct 18, 2026, 21 of 23
  rungs are 1-2¢ wide). Usually thin: team totals, halves and quarters, yardage and receptions
  ladders, small college games, most NBA/WNBA props; there were no college player props. Every
  row reports its own width and volume — judge each quote by those, not by its market type.
- **When a quote counts.** Only a trading market at most 2¢ wide with at least 500 contracts
  traded is a fair price; show others but never call them value. Judge a book price at the
  conservative end of the bid-ask band (`ev_low`), not only the mid. Between strikes, the scanner
  interpolates bids and asks separately and keeps the thinner neighbour's volume; an interpolated
  line gets a fair price but is never called value. NFL and college spreads use exact strikes
  only, since margins pile up on 3 and 7.
- **Too good to be true.** Each row carries the book's own no-vig chance (`book_p`) and its
  distance from the Kalshi mid (`gap`). On all 3,972 liquid, exact rows scanned Nov 2 - Dec 1,
  2026 the two were within 5 points (median 0.75, 99% within 2.9). A wider gap is flagged
  `suspect` and is never value: it far more likely means the wrong game, team or line, or news
  one side has not priced. Check those before trusting either number.

## 3. Multi-book odds (The Odds API — needs `ODDS_API_KEY`)

```bash
export ODDS_API_KEY=...        # free tier ~500 credits/month
python3 -m betlab fetch odds --league wnba --regions us us2 --best          # h2h, spreads, totals
python3 -m betlab fetch odds --league wnba --regions us eu us_ex --best     # + Pinnacle + exchanges
python3 -m betlab fetch odds --league wnba --event <id> --markets player_points player_rebounds
python3 -m betlab fetch value --league wnba --min-ev 0.02                   # soft book vs consensus
```
Cost: featured markets = markets × regions per call; event (props) calls = markets returned ×
regions. The `quota` field reports `x-requests-remaining` — check it before looping.
`value` devigs each book's two-way market, builds a sharp-weighted, **leave-one-out** consensus
(Pinnacle ×3, exchanges/low-vig books ×1.5) and lists prices that beat it — the most reliable
model-free +EV source.

**A book's own prices against the sharp price** (`betlab shop`): the exchange scan prices
DraftKings' lines only, so a FanDuel token needs FanDuel's prices. Save one pull with the book and
Pinnacle (`bookmakers=draftkings,fanduel,pinnacle` is one region's cost), then
```bash
python3 -m betlab shop --scan scan_nba.json --odds odds.json --odds-key nba --book fanduel --sport nba
python3 -m betlab shop --odds odds.json --odds-key ncaab --book fanduel --sport ncaab   # no exchange: Pinnacle alone
```
The fair chance is the lower of the Kalshi mid and Pinnacle's power no-vig price at the same line;
with Kalshi alone its bid end (`p_low`); with no scan, Pinnacle alone. Only the same bet at the same
number is compared (a different number is counted in `missing`), and each candidate carries the
flags the screens read. The output goes straight into `boost --json` and `quietday --json`.

## 4. Injuries, lineups, starters

| Sport | Must confirm | Where / when |
|---|---|---|
| WNBA | Out/Questionable list; minutes restrictions; lineups | Official report 5 p.m. local day before (1 p.m. game day on B2B 2nd night); lineups 30 min pre-tip |
| NBA | Same; rest decisions on B2Bs | Official report (5 p.m. local day before, updated); beat writers |
| NFL | QB/OL status | Wed–Fri practice reports; inactives 90 min before kickoff |
| MLB | Starting pitcher, lineup, weather | Probable starters; lineups ~2–4 h before first pitch |
| NHL | Starting goalie | Morning skate / ~1 h before puck drop |
| College | Injuries are thinly reported | Beat writers, school releases |

## 5. When the network is blocked

`betlab fetch` raises a `FetchError` that says so (common in sandboxed cloud sessions). Then:
1. Use WebSearch / WebFetch with the templates below; prefer primary sources (league site, team
   accounts) for injuries and two or more odds pages for lines.
2. Label every number: `ATL -4.5 (-110) · DraftKings via covers.com · 2026-10-04 10:12 ET`.
3. If you can't get a current price, produce fair prices and "bet at X or better" thresholds
   instead of recommendations.
4. Tell the user which hosts failed — they may be able to allow them in their environment.

```
<league> odds today <date>                 <away> vs <home> odds spread total
<team> injury report <date>                <player> status tonight
<league> line movement <team> <date>       <league> opening lines <date>
<player> props <date>                      <pitcher/goalie> starting <date>
<city> weather <game time> wind            <league> referee assignments <date>
```

## 6. Snapshot format (hand this to the analysis)

```
GAME  NY @ ATL · WNBA semis G1 · 2026-10-04 15:00 ET · status pre
LINES (best / book / time)   spread ATL -4.5 -105 FD 10:12 · total 168.5 o-108 FD · ML ATL -185 MGM
OPEN → NOW (DK)              ATL -2.5 → -4.5 · total 166.5 → 168.5 · ML -150 → -190
CONSENSUS NO-VIG             ATL cover 50.6% · over 50.2% · ATL win 64.1%  (5 books, Pinnacle incl.)
INJURIES                     ATL: none · NY: <player> questionable (ankle), 5 PM report
REST / SCHEDULE              ATL 3 days · NY 4 days · no travel back-to-back
NOTES                        lineups due 14:30 ET
```

## Freshness rules

- Lines: re-pull immediately before recommending; > 15 minutes old = stale.
- Injuries: after the official report, and again at lineup release.
- Never mix a morning injury status with an afternoon line (the line may already reflect news
  you haven't seen).
- Prefer the timestamped source when two sources disagree; if they still conflict, PASS.
