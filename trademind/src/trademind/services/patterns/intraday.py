"""T26 option A: the same swings, levels and words on 15-minute charts, with an intraday trade (D44).

Swings run on the continuous 15-minute series (across days, as a trader's 15-minute chart shows
several sessions). Each occurrence is measured with one intraday trade, fixed before any result:
- entry at the open of the bar after the confirming bar, only when that bar is the same session
  and opens in [09:30, 14:30);
- side from the move that confirmed the last pivot (both sides: intraday shorts are allowed);
- stop at the last pivot, target 2R from the entry; within a bar the stop is assumed first;
- if neither is hit, out at the open of the 15:15 bar (the 15:20 square-off), or the session's
  last close if that bar is missing;
- intraday costs and slippage, 1R = Rs 1,000, notional cap as configured (PLAN 6, 7).
"""

from __future__ import annotations

import bisect
import math
from datetime import time

import numpy as np
import pandas as pd

from trademind.services.market_data.resample import resample_bars
from trademind.services.paper_broker.costs import compute_costs, slippage_fraction
from trademind.services.patterns.levels import LOOKBACK, touches_at
from trademind.services.patterns.swings import ATR_MULT, atr, find_swings
from trademind.services.patterns.words import LENGTH, Rule, excursions, letters
from trademind.shared.clock import IST
from trademind.shared.config import AppConfig
from trademind.shared.enums import Segment

TIMEFRAME = 15
ENTRY_START, ENTRY_END, EXIT_AT = time(9, 30), time(14, 30), time(15, 15)


def bars_15(minutes: pd.DataFrame, cfg: AppConfig) -> pd.DataFrame:
    return resample_bars(minutes, TIMEFRAME, cfg.settings.session).reset_index(drop=True)


def simulate_day(
    o: np.ndarray,
    h: np.ndarray,
    lo: np.ndarray,
    c: np.ndarray,
    start: int,
    end: int,
    exit_open: bool,
    long: bool,
    stop: float,
    rule: Rule,
    slip: float,
    cfg: AppConfig,
) -> dict | None:
    """Entry at the open of bar `start`; bars start..end-1 can stop or target it. If neither, out at
    the open of bar `end` when `exit_open` (the 15:15 bar), else at the close of bar end-1."""
    sgn = 1.0 if long else -1.0
    entry = o[start] * (1 + sgn * slip)
    rpu = sgn * (entry - stop)
    if rpu <= 0 or sgn * (o[start] - stop) <= 0:
        return None
    target = entry + sgn * rule.target_r * rpu
    qty = min(math.floor(rule.risk_inr / rpu), math.floor(rule.max_notional_inr / entry))
    if qty < 1:
        return None
    raw, reason, k = (o[end], "SQUAREOFF", end) if exit_open else (c[end - 1], "SQUAREOFF", end - 1)
    for j in range(start, end):
        first = j > start
        hit_stop = (first and sgn * (o[j] - stop) <= 0) or (lo[j] <= stop if long else h[j] >= stop)
        if hit_stop:
            raw = o[j] if first and sgn * (o[j] - stop) <= 0 else stop
            reason, k = "STOP", j
            break
        hit_target = (first and sgn * (o[j] - target) >= 0) or (h[j] >= target if long else lo[j] <= target)
        if hit_target:
            raw = o[j] if first and sgn * (o[j] - target) >= 0 else target
            reason, k = "TARGET", j
            break
    mfe, mae = excursions(h, lo, start, k, long, entry, rpu, reason, stop, target)
    exit_price = raw * (1 - sgn * slip)
    gross = sgn * (exit_price - entry) * qty
    buy, sell = (entry, exit_price) if long else (exit_price, entry)
    cost = compute_costs(Segment.EQ_INTRADAY, buy * qty, sell * qty, cfg.costs).total
    risk = rpu * qty
    return {
        "entry": entry,
        "stop": stop,
        "target": target,
        "exit": exit_price,
        "exit_reason": reason,
        "bars_held": k - start + 1,
        "mfe_r": mfe,
        "mae_r": mae,
        "gross_r": gross / risk,
        "cost_r": cost / risk,
        "net_r": (gross - cost) / risk,
        "risk_pct": rpu / entry * 100,
    }


def symbol_events_15(
    b: pd.DataFrame,
    symbol: str,
    cfg: AppConfig,
    length: int = LENGTH,
    atr_mult: float = ATR_MULT,
    rule: Rule | None = None,
) -> list[dict]:
    """Every word occurrence on one stock's 15-minute bars, with its intraday trade."""
    rule = rule or Rule()
    o, h, lo, c = (b[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    ts = b["ts"].dt.tz_convert(IST)
    days = ts.dt.date.to_numpy()
    tod = ts.dt.time.to_numpy()
    a = atr(h, lo, c)
    piv = find_swings(h, lo, c, atr_mult)
    let = letters(piv, a)
    piv_i = [q.i for q in piv]  # only turns in the level lookback can touch (same result, faster)
    slip = slippage_fraction(Segment.EQ_INTRADAY, cfg.costs)
    # per bar: index of the first bar of the next session (the end of today's bars)
    change = np.flatnonzero(days[1:] != days[:-1]) + 1
    next_day = np.searchsorted(change, np.arange(len(days)), side="right")
    day_end = np.r_[change, len(days)][next_day]
    out = []
    for k in range(length, len(piv)):
        word = let[k - length + 1 : k + 1]
        if any(x is None for x in word):
            continue
        p = piv[k]
        s = p.confirmed + 1
        if s >= len(o) or days[s] != days[p.confirmed] or not (ENTRY_START <= tod[s] < ENTRY_END):
            continue
        e = int(day_end[s])
        sq = next((j for j in range(s + 1, e) if tod[j] >= EXIT_AT), None)
        end, exit_open = (sq, True) if sq is not None else (e, False)
        long = p.kind == "L"
        t = simulate_day(o, h, lo, c, s, end, exit_open, long, p.price, rule, slip, cfg)
        if t is None:
            continue
        out.append(
            {
                "symbol": symbol,
                "confirmed": days[p.confirmed],
                "ts": b["ts"].iloc[s],
                "word": " ".join(word),
                "side": "LONG" if long else "SHORT",
                "level_touches": touches_at(
                    p, piv[bisect.bisect_right(piv_i, p.confirmed - LOOKBACK) : k], a, p.confirmed
                ),
                **t,
            }
        )
    return out
