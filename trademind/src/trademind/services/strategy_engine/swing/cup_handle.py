"""`cup_handle` v1: William O'Neil / Varsity U-shaped Cup & Handle continuation breakout."""

from __future__ import annotations

import math

import numpy as np

from trademind.services.strategy_engine.base import StrategyParams
from trademind.services.strategy_engine.swing.base import SwingStrategy, register_swing
from trademind.services.strategy_engine.swing.indicators import CausalSwingTracker, clv
from trademind.services.swing.features import DailyView
from trademind.shared.enums import ExitReason
from trademind.shared.models import Signal


def _finite(*xs: float) -> bool:
    return all(math.isfinite(x) for x in xs)


@register_swing
class CupHandle(SwingStrategy):
    id = "cup_handle"
    version = "1"

    class Params(StrategyParams):
        cup_days: int = 50
        handle_days: int = 10
        min_cup_depth_pct: float = 10.0
        max_cup_depth_pct: float = 35.0
        min_right_rim_ratio: float = 0.88
        max_right_rim_ratio: float = 1.08
        max_handle_depth_pct: float = 12.0
        min_breakout_vol_ratio: float = 1.4
        min_breakout_clv: float = 0.25
        min_risk_pct: float = 1.5
        max_risk_pct: float = 10.0
        st_period: int = 10
        st_mult: float = 3.0
        max_hold_days: int = 150

    def __init__(self, params: dict | None = None) -> None:
        super().__init__(params)
        p = self.params
        self._tracker = CausalSwingTracker(st_period=p.st_period, st_mult=p.st_mult)

    def setup(self, v: DailyView) -> dict | None:
        """Detect Stage-2 uptrend, rounded U-cup, and shallow upper-half dry-volume handle."""
        p = self.params
        self._tracker.update(v)
        t = v.t
        min_t = max(200, p.cup_days + p.handle_days + 1)
        if t < min_t:
            return None

        f = v.f
        c = float(v.close[t])
        s50, s200 = float(f["sma50"][t]), float(f["sma200"][t])
        s200_20 = float(f["sma200"][t - 20])
        lo252, hi252 = float(f["low_252"][t]), float(f["high_252"][t])
        vol_avg = float(f["vol_sma50"][t - 1])
        if not _finite(c, s50, s200, s200_20, lo252, hi252, vol_avg) or vol_avg <= 0.0:
            return None

        # Primary Stage-2 uptrend qualification
        if not (c > s50 and c > s200 and s50 >= s200 * 0.98 and s200 > s200_20):
            return None
        if not (c >= 1.15 * lo252 and c >= 0.75 * hi252):
            return None

        h_start = t - p.handle_days
        c_start = h_start - p.cup_days
        cup_h = v.high[c_start:h_start]
        cup_lo = v.low[c_start:h_start]

        # U-shaped cup: left peak in first third, rounded floor in middle 60%, right recovery in final third
        third = max(5, p.cup_days // 3)
        mid_a = max(3, p.cup_days // 5)
        mid_b = p.cup_days - mid_a
        left_rim = float(np.max(cup_h[:third]))
        cup_low = float(np.min(cup_lo[mid_a:mid_b]))
        right_rim = float(np.max(cup_h[-third:]))
        if left_rim <= 0.0 or cup_low <= 0.0:
            return None
        # True cup floor must lie below both rims
        if float(np.min(cup_lo)) < cup_low * 0.98:
            return None

        cup_depth_pct = (left_rim - cup_low) / left_rim * 100.0
        if not (p.min_cup_depth_pct <= cup_depth_pct <= p.max_cup_depth_pct):
            return None
        if not (p.min_right_rim_ratio * left_rim <= right_rim <= p.max_right_rim_ratio * left_rim):
            return None

        # Shallow, upper-half, drying-volume handle right before today
        han_h = v.high[h_start:t]
        han_lo = v.low[h_start:t]
        han_v = v.volume[h_start:t]
        handle_high = float(np.max(han_h))
        handle_low = float(np.min(han_lo))
        if handle_high <= 0.0:
            return None

        cup_midpoint = cup_low + 0.50 * (right_rim - cup_low)
        if handle_low < cup_midpoint:
            return None
        if handle_high > max(left_rim, right_rim) * 1.05:
            return None

        handle_depth_pct = (handle_high - handle_low) / handle_high * 100.0
        if handle_depth_pct > p.max_handle_depth_pct:
            return None
        if float(np.mean(han_v)) >= vol_avg:
            return None

        return {
            "pivot": handle_high,
            "stop": handle_low,
            "cup_depth_pct": cup_depth_pct,
            "handle_depth_pct": handle_depth_pct,
            "vol_sma50_prev": vol_avg,
        }

    def on_close(self, v: DailyView) -> Signal | None:
        p = self.params
        s = self.setup(v)
        if s is None:
            return None
        t = v.t
        c = float(v.close[t])
        o = float(v.open[t])
        vol = float(v.volume[t])
        clv_val = float(clv(v.high[t : t + 1], v.low[t : t + 1], v.close[t : t + 1])[0])
        if not (
            c > s["pivot"]
            and c > o
            and clv_val >= p.min_breakout_clv
            and vol >= p.min_breakout_vol_ratio * s["vol_sma50_prev"]
        ):
            return None

        stop = float(s["stop"])
        risk_pct = (c - stop) / c * 100.0 if c > 0.0 else 0.0
        if not (p.min_risk_pct <= risk_pct <= p.max_risk_pct):
            return None

        return self.signal(
            v,
            stop,
            "cup and handle breakout",
            {
                "pivot": float(s["pivot"]),
                "cup_depth_pct": float(s["cup_depth_pct"]),
                "handle_depth_pct": float(s["handle_depth_pct"]),
                "breakout_vol_ratio": float(vol / s["vol_sma50_prev"]),
                "clv": clv_val,
            },
        )

    def exit_mark(self, v: DailyView, held_days: int) -> ExitReason | None:
        snap = self._tracker.update(v)
        if held_days >= 2 and snap.st_dir == -1:
            return ExitReason.RULE
        if held_days >= self.params.max_hold_days:
            return ExitReason.TIME
        return None
