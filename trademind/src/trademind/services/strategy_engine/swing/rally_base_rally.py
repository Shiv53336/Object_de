"""`rally_base_rally` v1: institutional leg-in rally, tight upper base, and leg-out breakout."""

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
class RallyBaseRally(SwingStrategy):
    id = "rally_base_rally"
    version = "1"

    class Params(StrategyParams):
        rally_days: int = 6
        base_days: int = 5
        min_rally_pct: float = 7.0
        min_rally_vol_ratio: float = 1.15
        max_base_range_pct: float = 8.0
        min_breakout_vol_ratio: float = 1.3
        min_breakout_clv: float = 0.30
        min_risk_pct: float = 1.5
        max_risk_pct: float = 9.0
        st_period: int = 10
        st_mult: float = 3.0
        max_hold_days: int = 120

    def __init__(self, params: dict | None = None) -> None:
        super().__init__(params)
        p = self.params
        self._tracker = CausalSwingTracker(st_period=p.st_period, st_mult=p.st_mult)

    def setup(self, v: DailyView) -> dict | None:
        """Detect Stage-2 uptrend, impulsive leg-in rally, and tight upper pause base."""
        p = self.params
        self._tracker.update(v)
        t = v.t
        min_t = max(200, p.rally_days + p.base_days + 1)
        if t < min_t:
            return None

        f = v.f
        c = float(v.close[t])
        s50, s200 = float(f["sma50"][t]), float(f["sma200"][t])
        s200_20 = float(f["sma200"][t - 20])
        hi252 = float(f["high_252"][t])
        vol_avg = float(f["vol_sma50"][t - 1])
        if not _finite(c, s50, s200, s200_20, hi252, vol_avg) or vol_avg <= 0.0:
            return None

        if not (c > s50 > s200 and s200 > s200_20 and c >= 0.75 * hi252):
            return None

        b_start = t - p.base_days
        r_start = b_start - p.rally_days

        # 1. Impulsive leg-in rally with strong volume
        rally_low = float(np.min(v.low[r_start:b_start]))
        rally_high = float(np.max(v.high[r_start:b_start]))
        rally_end_c = float(v.close[b_start - 1])
        rally_start_px = min(float(v.open[r_start]), float(v.low[r_start]))
        if rally_start_px <= 0.0:
            return None
        rally_gain_pct = (rally_end_c - rally_start_px) / rally_start_px * 100.0
        if rally_gain_pct < p.min_rally_pct:
            return None
        rally_vol = float(np.mean(v.volume[r_start:b_start]))
        if rally_vol < p.min_rally_vol_ratio * vol_avg:
            return None

        # 2. Tight horizontal base holding in upper half of the impulse with lighter volume
        base_high = float(np.max(v.high[b_start:t]))
        base_low = float(np.min(v.low[b_start:t]))
        if base_low <= 0.0:
            return None
        base_range_pct = (base_high - base_low) / base_low * 100.0
        if base_range_pct > p.max_base_range_pct:
            return None
        if base_low < rally_low + 0.50 * (rally_high - rally_low):
            return None
        if float(np.mean(v.volume[b_start:t])) >= rally_vol:
            return None

        return {
            "pivot": base_high,
            "stop": base_low,
            "rally_gain_pct": rally_gain_pct,
            "base_range_pct": base_range_pct,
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
            "rally-base-rally breakout",
            {
                "pivot": float(s["pivot"]),
                "rally_gain_pct": float(s["rally_gain_pct"]),
                "base_range_pct": float(s["base_range_pct"]),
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
