"""`accum_dist_breakout` v1: Zerodha Varsity Dow Accumulation/Markup + Volume Triple Confirmation.

Identifies constructive consolidation bases with positive Chaikin Money Flow (CMF) and a fresh
Accumulation/Distribution (CLV * volume) breakout accompanied by high-volume price breakout.
Rides winners without a fixed target using a causal Supertrend ATR trailing exit.
"""

from __future__ import annotations

import math

import numpy as np

from trademind.services.strategy_engine.base import StrategyParams
from trademind.services.strategy_engine.swing.base import SwingStrategy, register_swing
from trademind.services.strategy_engine.swing.indicators import CausalSwingTracker, clv, cmf
from trademind.services.swing.features import DailyView
from trademind.shared.enums import ExitReason
from trademind.shared.models import Signal


def _finite(*xs: float) -> bool:
    return all(math.isfinite(x) for x in xs)


@register_swing
class AccumDistBreakout(SwingStrategy):
    id = "accum_dist_breakout"
    version = "1"

    class Params(StrategyParams):
        base_lookback: int = 35
        max_base_range_pct: float = 28.0
        cmf_period: int = 20
        min_cmf: float = 0.08
        min_breakout_clv: float = 0.35
        min_breakout_vol_ratio: float = 1.5
        stop_lookback: int = 10
        min_risk_pct: float = 1.5
        max_risk_pct: float = 9.5
        st_period: int = 10
        st_mult: float = 3.0
        max_hold_days: int = 120

    def __init__(self, params: dict | None = None) -> None:
        super().__init__(params)
        p = self.params
        self._tracker = CausalSwingTracker(st_period=p.st_period, st_mult=p.st_mult)

    def setup(self, v: DailyView) -> dict | None:
        """Check Dow Stage-1/2 trend, tight base, CMF >= min_cmf, and A/D accumulation breakout."""
        p = self.params
        snap = self._tracker.update(v)
        t = v.t
        min_t = max(200, p.base_lookback + 1, p.cmf_period, p.stop_lookback)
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

        # Dow Stage-2 / late Stage-1 trend qualification
        if not (c > s50 and c > s200 and s50 >= s200 * 0.98 and s200 > s200_20):
            return None
        if not (c >= 1.15 * lo252 and c >= 0.70 * hi252):
            return None

        # Tight constructive consolidation base before today
        w = slice(t - p.base_lookback, t)
        base_high = float(np.max(v.high[w]))
        base_low = float(np.min(v.low[w]))
        if base_low <= 0.0:
            return None
        base_range_pct = (base_high - base_low) / base_low * 100.0
        if base_range_pct > p.max_base_range_pct:
            return None

        # Chaikin Money Flow & Accumulation/Distribution surge (causal over last cmf_period bars)
        w_cmf = slice(t - p.cmf_period + 1, t + 1)
        cmf_val = float(cmf(v.high[w_cmf], v.low[w_cmf], v.close[w_cmf], v.volume[w_cmf], p.cmf_period)[-1])
        if not math.isfinite(cmf_val) or cmf_val < p.min_cmf:
            return None

        ad_hist = snap.ad_hist
        if len(ad_hist) < p.base_lookback + 1:
            return None
        ad_prior_max = max(ad_hist[-(p.base_lookback + 1) : -1])
        if not (snap.ad_val > ad_prior_max):
            return None

        return {
            "pivot": base_high,
            "base_range_pct": base_range_pct,
            "cmf": cmf_val,
            "vol_sma50_prev": vol_avg,
            "st_line": snap.st_line,
            "st_dir": snap.st_dir,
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

        stop = float(np.min(v.low[t - p.stop_lookback + 1 : t + 1]))
        risk_pct = (c - stop) / c * 100.0 if c > 0.0 else 0.0
        if not (p.min_risk_pct <= risk_pct <= p.max_risk_pct):
            return None

        return self.signal(
            v,
            stop,
            "accum_dist breakout",
            {
                "pivot": float(s["pivot"]),
                "base_range_pct": float(s["base_range_pct"]),
                "cmf": float(s["cmf"]),
                "clv": clv_val,
                "breakout_vol_ratio": float(vol / s["vol_sma50_prev"]),
                "st_line": float(s["st_line"]),
            },
        )

    def exit_mark(self, v: DailyView, held_days: int) -> ExitReason | None:
        snap = self._tracker.update(v)
        if held_days >= 2 and snap.st_dir == -1:
            return ExitReason.RULE
        if held_days >= self.params.max_hold_days:
            return ExitReason.TIME
        return None
