"""`swing_vcp_v2` v1: relaxed NSE Volatility Contraction Pattern + uncapped ATR/Supertrend trailing exit."""

from __future__ import annotations

import math

import numpy as np

from trademind.services.strategy_engine.base import StrategyParams
from trademind.services.strategy_engine.swing.base import SwingStrategy, register_swing
from trademind.services.strategy_engine.swing.indicators import CausalSwingTracker
from trademind.services.strategy_engine.swing.swing_vcp import depths, zigzag
from trademind.services.swing.features import DailyView
from trademind.shared.enums import ExitReason
from trademind.shared.models import Signal


def _finite(*xs: float) -> bool:
    return all(math.isfinite(x) for x in xs)


@register_swing
class SwingVcpV2(SwingStrategy):
    id = "swing_vcp_v2"
    version = "1"

    class Params(StrategyParams):
        base_lookback: int = 60
        zigzag_pct: float = 2.5
        min_contractions: int = 2
        max_contractions: int = 5
        max_first_depth_pct: float = 35.0
        max_depth_ratio: float = 0.85
        max_last_depth_pct: float = 12.0
        dryup_days: int = 5
        min_breakout_vol_ratio: float = 1.3
        stop_lookback: int = 10
        min_risk_pct: float = 1.5
        max_risk_pct: float = 10.0
        st_period: int = 10
        st_mult: float = 3.0
        exit_mode: str = "supertrend"  # "supertrend" | "ema20" | "sma50"
        max_hold_days: int = 120

    def __init__(self, params: dict | None = None) -> None:
        super().__init__(params)
        p = self.params
        self._tracker = CausalSwingTracker(st_period=p.st_period, st_mult=p.st_mult)

    def setup(self, v: DailyView) -> dict | None:
        """Relaxed Stage-2 + multi-contraction VCP setup on day ``t``."""
        p = self.params
        self._tracker.update(v)
        t = v.t
        if t < max(20, p.base_lookback, p.stop_lookback - 1):
            return None
        f = v.f
        c = float(v.close[t])
        s50, s150, s200 = float(f["sma50"][t]), float(f["sma150"][t]), float(f["sma200"][t])
        s200_20, lo252, hi252 = float(f["sma200"][t - 20]), float(f["low_252"][t]), float(f["high_252"][t])
        if not _finite(c, s50, s150, s200, s200_20, lo252, hi252):
            return None
        if not (c > s50 > s150 > s200 and s200 > s200_20):
            return None
        if not (c >= 1.20 * lo252 and c >= 0.70 * hi252):
            return None
        w = slice(t - p.base_lookback, t)
        swings, pivot = zigzag(v.high[w], v.low[w], p.zigzag_pct / 100.0)
        d = depths(swings)
        if not p.min_contractions <= len(swings) <= p.max_contractions:
            return None
        if d[0] > p.max_first_depth_pct:
            return None
        if any(d[k + 1] > p.max_depth_ratio * d[k] for k in range(len(d) - 1)):
            return None
        if d[-1] > p.max_last_depth_pct:
            return None
        vol_avg = float(f["vol_sma50"][t - 1])
        dry = float(np.mean(v.volume[t - p.dryup_days : t]))
        if not (math.isfinite(vol_avg) and vol_avg > 0.0 and dry < vol_avg):
            return None
        return {"pivot": pivot, "depths": d, "vol_sma50_prev": vol_avg, "dryup_volume": dry}

    def on_close(self, v: DailyView) -> Signal | None:
        p = self.params
        s = self.setup(v)
        if s is None:
            return None
        t = v.t
        c, vol = float(v.close[t]), float(v.volume[t])
        if not (c > s["pivot"] and vol >= p.min_breakout_vol_ratio * s["vol_sma50_prev"]):
            return None
        stop = float(np.min(v.low[t - p.stop_lookback + 1 : t + 1]))
        risk_pct = (c - stop) / c * 100.0 if c > 0.0 else 0.0
        if not (p.min_risk_pct <= risk_pct <= p.max_risk_pct):
            return None
        f = v.f
        return self.signal(
            v,
            stop,
            "vcp_v2 breakout",
            {
                "pivot": float(s["pivot"]),
                "n_contractions": len(s["depths"]),
                "depths": [float(x) for x in s["depths"]],
                "breakout_vol_ratio": float(vol / s["vol_sma50_prev"]),
                "dist_from_high_252_pct": float((f["high_252"][t] - c) / f["high_252"][t] * 100.0),
                "sma50": float(f["sma50"][t]),
            },
        )

    def exit_mark(self, v: DailyView, held_days: int) -> ExitReason | None:
        p = self.params
        snap = self._tracker.update(v)
        t = v.t
        if held_days >= 2:
            if p.exit_mode == "supertrend":
                if snap.st_dir == -1:
                    return ExitReason.RULE
            elif p.exit_mode == "ema20":
                if math.isfinite(snap.ema20) and float(v.close[t]) < snap.ema20:
                    return ExitReason.RULE
            elif math.isfinite(v.f["sma50"][t]) and float(v.close[t]) < float(v.f["sma50"][t]):
                return ExitReason.RULE
        if held_days >= p.max_hold_days:
            return ExitReason.TIME
        return None
