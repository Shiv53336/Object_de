"""`swing_vcp` v1: volatility contraction pattern on daily bars (STRATEGIES D.1, approved D35)."""

from __future__ import annotations

import math

import numpy as np

from trademind.services.strategy_engine.base import StrategyParams
from trademind.services.strategy_engine.swing.base import SwingStrategy, register_swing
from trademind.services.swing.features import DailyView
from trademind.shared.enums import ExitReason
from trademind.shared.models import Signal


def zigzag(high: np.ndarray, low: np.ndarray, thr: float) -> tuple[list[tuple[float, float]], float]:
    """STRATEGIES D.1 pseudo-code, line for line. Returns ((peak, trough) pairs, pivot)."""
    i0 = int(np.argmax(high))  # leftmost maximum on ties
    peak = float(high[i0])
    mode = "down"
    run_low = math.inf
    run_high = peak
    swings: list[tuple[float, float]] = []
    for j in range(i0 + 1, len(high)):
        if mode == "down":
            run_low = min(run_low, float(low[j]))
            if (peak - run_low) / peak >= thr and high[j] >= run_low * (1 + thr):
                swings.append((peak, run_low))
                mode = "up"
                run_high = float(high[j])
        else:
            run_high = max(run_high, float(high[j]))
            if low[j] <= run_high * (1 - thr):
                peak = run_high
                mode = "down"
                run_low = float(low[j])
    if mode == "down" and run_low != math.inf and (peak - run_low) / peak >= thr:
        swings.append((peak, run_low))  # unfinished final pullback counts
    pivot = run_high if mode == "up" else peak
    return swings, pivot


def depths(swings: list[tuple[float, float]]) -> list[float]:
    return [(p - t) / p * 100 for p, t in swings]


def _finite(*xs: float) -> bool:
    return all(math.isfinite(x) for x in xs)


@register_swing
class SwingVcp(SwingStrategy):
    id = "swing_vcp"
    version = "1"

    class Params(StrategyParams):
        base_lookback: int = 65
        zigzag_pct: float = 3.0
        min_contractions: int = 2
        max_contractions: int = 4
        max_first_depth_pct: float = 35
        max_depth_ratio: float = 0.7
        max_last_depth_pct: float = 10
        dryup_days: int = 10
        min_breakout_vol_ratio: float = 1.5
        stop_lookback: int = 10
        max_risk_pct: float = 8.0
        max_hold_days: int = 40

    def setup(self, v: DailyView) -> dict | None:
        """Conditions 1-8 on day t. Returns the pattern facts, or None if any condition fails."""
        p = self.params
        t = v.t
        if t < max(20, p.base_lookback, p.stop_lookback - 1):
            return None
        f = v.f
        c, s50, s150, s200 = v.close[t], f["sma50"][t], f["sma150"][t], f["sma200"][t]
        s200_20, lo252, hi252 = f["sma200"][t - 20], f["low_252"][t], f["high_252"][t]
        if not _finite(c, s50, s150, s200, s200_20, lo252, hi252):
            return None
        if not (c > s50 > s150 > s200):                      # 1
            return None
        if not s200 > s200_20:                                # 2
            return None
        if not (c >= 1.25 * lo252 and c >= 0.75 * hi252):     # 3
            return None
        w = slice(t - p.base_lookback, t)                     # base_lookback sessions ending t-1
        swings, pivot = zigzag(v.high[w], v.low[w], p.zigzag_pct / 100)
        d = depths(swings)
        if not p.min_contractions <= len(swings) <= p.max_contractions:  # 4
            return None
        if d[0] > p.max_first_depth_pct:                      # 5
            return None
        if any(d[k + 1] > p.max_depth_ratio * d[k] for k in range(len(d) - 1)):  # 6
            return None
        if d[-1] > p.max_last_depth_pct:                      # 7
            return None
        vol_avg = f["vol_sma50"][t - 1]
        dry = float(np.mean(v.volume[t - p.dryup_days:t]))
        if not (math.isfinite(vol_avg) and dry < vol_avg):    # 8
            return None
        return {"pivot": pivot, "depths": d, "vol_sma50_prev": vol_avg, "dryup_volume": dry}

    def on_close(self, v: DailyView) -> Signal | None:
        p = self.params
        s = self.setup(v)
        if s is None:
            return None
        t = v.t
        c, vol = v.close[t], v.volume[t]
        if not (c > s["pivot"] and vol >= p.min_breakout_vol_ratio * s["vol_sma50_prev"]):  # trigger
            return None
        stop = float(np.min(v.low[t - p.stop_lookback + 1:t + 1]))
        if (c - stop) / c * 100 > p.max_risk_pct:
            return None
        f = v.f
        return self.signal(v, stop, "vcp breakout", {
            "pivot": float(s["pivot"]),
            "n_contractions": len(s["depths"]),
            "depths": [float(x) for x in s["depths"]],
            "breakout_vol_ratio": float(vol / s["vol_sma50_prev"]),
            "dist_from_high_252_pct": float((f["high_252"][t] - c) / f["high_252"][t] * 100),
            "sma50": float(f["sma50"][t]),
        })

    def exit_mark(self, v: DailyView, held_days: int) -> ExitReason | None:
        t = v.t
        below = held_days >= 2 and math.isfinite(v.f["sma50"][t]) and v.close[t] < v.f["sma50"][t]
        if below:
            return ExitReason.RULE  # if both apply, RULE (D.1 clarifications)
        if held_days >= self.params.max_hold_days:
            return ExitReason.TIME
        return None
