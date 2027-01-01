# No-boost ideas tested on Dec 1, 2026

Research scripts behind the "Already tested" list in `.claude/skills/backtesting/SKILL.md`. They are a
record of what was run, not maintained tools: no tests, and the data they read is not bundled.
Run them from the repo root with `PYTHONPATH=$PWD`.

| Script | What it did |
|---|---|
| `DESIGN.txt` | The designs for the opening-line tests, each written before its outcome was looked at, and the result of the December check (design 3, Jan 1, 2027) |
| `espn_lines.py` | DraftKings opening and closing lines plus final scores from ESPN game summaries (ESPN holds these from late Nov 2025 on) |
| `form_test.py` | Opening lines vs recent team form, blind bets, and how far lines move (design 1) |
| `ratings_test.py` | Opening lines against the Kalman ratings through `betlab.backtest` (designs 2 and 3) |
| `dk_close_fetch.py` | DraftKings' own closing line for every game in a set of saved morning scans |
| `dk_close_analyze.py` | Value of each morning price at that close, by how it compared with the exchange |
| `four_books.py` | Best price at DraftKings/FanDuel vs four NC books, against Pinnacle's no-vig price |
| `props_vs_pinnacle.py` | NBA prop prices at four books against Pinnacle's no-vig price and the other books' average |

The morning-scan rows and their closes for Nov 2 - Dec 1, 2026 are kept as one document per day in
the `lines` collection of the Today's Bet page; `python3 -m betlab kalshi lines` writes the same
shape for a new day.
