"""`supertrend_trend` v1: Zerodha Varsity dual-EMA trend filter + Supertrend flip trend following."""

from __future__ import annotations

import math

from trademind.services.strategy_engine.base import StrategyParams
from trademind.services.strategy_engine.swing.base import SwingStrategy, register_swing
from trademind.services.strategy_engine.swing.indicators import CausalSwingTracker
from trademind.services.swing.features import DailyView
from trademind.shared.enums import ExitReason
from trademind.shared.models import Signal


def _finite(*xs: float) -> bool:
    return all(math.isfinite(x) for x in xs)


@register_swing
class SupertrendTrend(SwingStrategy):
    id = "supertrend_trend"
    version = "2"
    block_bear_regime = True

    class Params(StrategyParams):
        ema_fast: int = 20
        ema_slow: int = 50
        st_period: int = 10
        st_mult: float = 3.0
        min_vol_ratio: float = 1.1
        min_dist_high252_ratio: float = 0.75
        min_risk_pct: float = 1.5
        max_risk_pct: float = 10.0
        lock_trigger_r: float = 2.5
        lock_atr_mult: float = 1.5
        max_hold_days: int = 180

    def __init__(self, params: dict | None = None) -> None:
        super().__init__(params)
        p = self.params
        self._tracker = CausalSwingTracker(
            st_period=p.st_period,
            st_mult=p.st_mult,
            ema_fast=p.ema_fast,
            ema_slow=p.ema_slow,
        )
        self._pending_stop: dict[str, float] = {}
        self._pos_state: dict[str, list[float]] = {}

    def on_close(self, v: DailyView) -> Signal | None:
        p = self.params
        snap = self._tracker.update(v)
        t = v.t
        if t < 200:
            return None

        f = v.f
        c = float(v.close[t])
        o = float(v.open[t])
        vol = float(v.volume[t])
        s200 = float(f["sma200"][t])
        s200_20 = float(f["sma200"][t - 20])
        hi252 = float(f["high_252"][t])
        vol_avg = float(f["vol_sma50"][t - 1])
        if not _finite(c, o, vol, s200, s200_20, hi252, vol_avg, snap.ema20, snap.ema50, snap.st_line):
            return None
        if vol_avg <= 0.0:
            return None

        # Varsity trend qualification: aligned EMAs above rising SMA200 + near 52w high
        if not (c > s200 and s200 > s200_20 and snap.ema20 > snap.ema50 and snap.ema50 >= s200 * 0.98):
            return None
        if c < p.min_dist_high252_ratio * hi252:
            return None

        # Bullish Supertrend flip trigger with positive candle and volume participation
        if not (snap.prev_st_dir == -1 and snap.st_dir == 1):
            return None
        if not (c > o and vol >= p.min_vol_ratio * vol_avg):
            return None

        stop = float(snap.st_line)
        risk_pct = (c - stop) / c * 100.0 if c > 0.0 else 0.0
        if not (p.min_risk_pct <= risk_pct <= p.max_risk_pct):
            return None

        self._pending_stop[v.symbol] = stop
        return self.signal(
            v,
            stop,
            "supertrend flip trend",
            {
                "ema20": float(snap.ema20),
                "ema50": float(snap.ema50),
                "sma200": s200,
                "st_line": stop,
                "atr14": float(snap.atr14),
                "vol_ratio": float(vol / vol_avg),
            },
        )

    def exit_mark(self, v: DailyView, held_days: int) -> ExitReason | None:
        p = self.params
        snap = self._tracker.update(v)
        t = v.t
        sym = v.symbol
        if held_days == 1:
            entry_open = float(v.open[t])
            stop = self._pending_stop.get(sym, entry_open * 0.95)
            risk = max(1e-6, entry_open - stop)
            self._pos_state[sym] = [entry_open, risk, float(v.close[t])]
        elif held_days >= 2:
            st = self._pos_state.get(sym)
            if st is not None:
                cur_c = float(v.close[t])
                st[2] = max(st[2], cur_c)
                mfe_r = (st[2] - st[0]) / st[1]
                if mfe_r >= p.lock_trigger_r and math.isfinite(snap.atr14):
                    if cur_c < st[2] - p.lock_atr_mult * snap.atr14:
                        return ExitReason.RULE
        if held_days >= 2 and snap.st_dir == -1:
            return ExitReason.RULE
        if held_days >= p.max_hold_days:
            return ExitReason.TIME
        return None
