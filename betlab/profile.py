"""Bettor profile: bankroll, risk limits, thresholds and preferences.

Lookup order: explicit path -> $BETLAB_PROFILE -> config/profile.json ->
config/profile.example.json -> built-in defaults.  Values are merged over
DEFAULTS so a profile only needs the keys it changes.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Optional

from .kelly import StakeLimits

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict = {
    "bankroll": 1000.0,
    "unit_pct": 0.01,
    "kelly_multiplier": 0.25,
    "prop_kelly_multiplier": 0.15,
    "max_bet_pct": 0.03,
    "max_daily_pct": 0.10,
    "max_game_pct": 0.04,
    "max_sport_pct": 0.08,
    "min_stake": 1.0,
    "round_to": 1.0,
    # Minimum EV (fraction of stake) after blending with the market, by market type.
    "min_ev": {"spread": 0.02, "total": 0.02, "moneyline": 0.025, "team_total": 0.03, "period": 0.03,
               "prop": 0.04, "parlay": 0.08, "sgp": 0.10, "future": 0.06, "series": 0.03},
    # Weight on the model when blending with the devigged market (logit space).
    "model_weight": {
        "default": {"spread": 0.15, "total": 0.2, "moneyline": 0.15, "prop": 0.5},
        "WNBA": {"spread": 0.15, "total": 0.35, "moneyline": 0.15, "prop": 0.5},
        # NFL ratings vs closing lines, 2021-25 walk-forward: best blend weight 0 (see betlab/nfl.py)
        "NFL": {"spread": 0.0, "total": 0.0, "moneyline": 0.0, "prop": 0.5},
    },
    "devig_method": "multiplicative",
    # Opt-in: on a day with no value bet, name the one single bet closest to the sharp fair price,
    # labelled entertainment, at a small fixed stake (see betlab/quietday.py).
    "quiet_day_pick": {"enabled": False, "stake_pct": 0.01, "max_cost_pct": 0.03, "max_per_day": 1},
    "stop_loss_drawdown_pct": 0.20,
    "daily_stop_loss_pct": 0.05,
    "books": ["DraftKings", "FanDuel", "BetMGM", "Caesars", "Fanatics", "theScore Bet"],
    "state": None,
    "sports": ["WNBA", "NBA", "NFL", "MLB", "NHL", "NCAAF", "NCAAB"],
    "timezone": "America/New_York",
    "ledger_path": "data/ledger/bets.jsonl",
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if k.startswith("_"):
            continue
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def profile_path(path: Optional[str] = None) -> Optional[Path]:
    for cand in (path, os.environ.get("BETLAB_PROFILE"), ROOT / "config" / "profile.json",
                 ROOT / "config" / "profile.example.json"):
        if cand and Path(cand).exists():
            return Path(cand)
    return None


def load_profile(path: Optional[str] = None) -> dict:
    p = profile_path(path)
    prof = DEFAULTS
    if p is not None:
        with open(p) as f:
            prof = _merge(DEFAULTS, json.load(f))
        prof["_source"] = str(p)
    else:
        prof = copy.deepcopy(DEFAULTS)
        prof["_source"] = "built-in defaults"
    validate(prof)
    return prof


def validate(p: dict) -> None:
    if float(p["bankroll"]) <= 0:
        raise ValueError("bankroll must be > 0")
    for k in ("unit_pct", "kelly_multiplier", "max_bet_pct", "max_daily_pct", "max_game_pct", "max_sport_pct"):
        v = float(p[k])
        if not 0 < v <= 1:
            raise ValueError(f"{k} must be in (0, 1], got {v}")
    if float(p["kelly_multiplier"]) > 0.5:
        raise ValueError("kelly_multiplier above 0.5 is not allowed: model error makes >half-Kelly a bankroll risk")
    if float(p["max_bet_pct"]) > 0.05:
        raise ValueError("max_bet_pct above 5% of bankroll per bet is not allowed")
    q = p.get("quiet_day_pick") or {}
    if float(q.get("stake_pct", 0.01)) > 0.02:
        raise ValueError("quiet_day_pick.stake_pct above 2% of bankroll is not allowed: it is a bet with no edge")
    if not 0 <= float(q.get("max_cost_pct", 0.03)) <= 0.05:
        raise ValueError("quiet_day_pick.max_cost_pct must be in [0, 0.05]")


def unit_size(p: dict) -> float:
    return round(float(p["bankroll"]) * float(p["unit_pct"]), 2)


def stake_limits(p: dict) -> StakeLimits:
    return StakeLimits.from_profile(p)


# Other spellings of the markets in ``min_ev`` (slip legs, The Odds API keys, plain words).
MARKET_ALIASES = {
    "ml": "moneyline", "h2h": "moneyline", "moneylines": "moneyline",
    "spreads": "spread", "runline": "spread", "run_line": "spread", "puckline": "spread", "puck_line": "spread",
    "handicap": "spread", "alt_spread": "spread", "alternate_spreads": "spread",
    "totals": "total", "alt_total": "total", "alternate_totals": "total", "over_under": "total",
    "team_totals": "team_total",
    "props": "prop", "player": "prop", "td": "prop", "anytime_td": "prop",
    "parlays": "parlay",
    "sgps": "sgp", "sgpx": "sgp", "same_game_parlay": "sgp",
    "futures": "future", "outright": "future",
}
_PERIOD = ("period", "1h", "2h", "1q", "2q", "3q", "4q", "f5", "half", "quarter")


def market_key(market: str) -> str:
    """The ``min_ev`` key a market name means: 'ML' -> moneyline, 'props' -> prop, 'same-game parlay' -> sgp,
    '1h_spread' or 'totals_1st_5_innings' -> period.  A name it cannot read is returned as it came."""
    m = str(market or "").strip().lower().replace("-", "_").replace(" ", "_")
    if m in MARKET_ALIASES:
        return MARKET_ALIASES[m]
    if m.startswith("player_"):
        return "prop"
    if m.startswith(_PERIOD) or "_1st_" in m:
        return "period"
    return m


def min_ev_for(p: dict, market: str) -> float:
    """The value bar for a market.  A name that is not a known market is an error, never the lowest bar:
    a typo must not make a prop or a parlay easier to pass."""
    m = market_key(market)
    table = p.get("min_ev") or {}
    if m in table:
        return float(table[m])
    if m in DEFAULTS["min_ev"]:
        return float(DEFAULTS["min_ev"][m])
    raise ValueError(f"unknown market {market!r} for the value bar: use one of {', '.join(sorted(DEFAULTS['min_ev']))}")


def model_weight_for(p: dict, sport: str, market: str) -> float:
    mw = p.get("model_weight", {})
    sp = mw.get(sport.upper(), {})
    if market in sp:
        return float(sp[market])
    return float(mw.get("default", {}).get(market, 0.2))
