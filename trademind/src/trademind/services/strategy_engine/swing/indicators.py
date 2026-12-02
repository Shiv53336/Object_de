"""Strictly causal daily indicators for Varsity-aligned swing strategies.

Every standalone array function and incremental updater uses bars up to and including ``t`` only:
``fn(x[:t+1])[t] == fn(x)[t]`` for every bar ``t``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from trademind.services.swing.features import DailyView


def clv(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    """Close Location Value in [-1, 1]; 0 when high == low."""
    h = np.asarray(high, dtype=float)
    lo = np.asarray(low, dtype=float)
    c = np.asarray(close, dtype=float)
    span = h - lo
    out = np.zeros_like(c, dtype=float)
    valid = span > 0.0
    out[valid] = ((c[valid] - lo[valid]) - (h[valid] - c[valid])) / span[valid]
    return out


def ad_line(high: np.ndarray, low: np.ndarray, close: np.ndarray, volume: np.ndarray) -> np.ndarray:
    """Chaikin Accumulation/Distribution cumulative line (CLV * volume)."""
    v = np.nan_to_num(np.asarray(volume, dtype=float), nan=0.0)
    mf = np.nan_to_num(clv(high, low, close), nan=0.0) * v
    return np.cumsum(mf)


def cmf(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    volume: np.ndarray,
    period: int = 20,
) -> np.ndarray:
    """Chaikin Money Flow over trailing ``period`` bars; NaN until window is full."""
    if period <= 0:
        raise ValueError("period must be positive")
    n = len(close)
    out = np.full(n, np.nan, dtype=float)
    if n < period:
        return out
    v = np.nan_to_num(np.asarray(volume, dtype=float), nan=0.0)
    mf = np.nan_to_num(clv(high, low, close), nan=0.0) * v
    csum_mf = np.concatenate(([0.0], np.cumsum(mf)))
    csum_v = np.concatenate(([0.0], np.cumsum(v)))
    mf_win = csum_mf[period:] - csum_mf[:-period]
    v_win = csum_v[period:] - csum_v[:-period]
    valid = v_win > 0.0
    out_slice = out[period - 1 :]
    out_slice[valid] = mf_win[valid] / v_win[valid]
    return out


def ema(values: np.ndarray, period: int) -> np.ndarray:
    """Exponential moving average seeded by first finite ``period``-bar SMA."""
    if period <= 0:
        raise ValueError("period must be positive")
    x = np.asarray(values, dtype=float)
    n = len(x)
    out = np.full(n, np.nan, dtype=float)
    if n < period:
        return out
    alpha = 2.0 / (period + 1.0)
    # Find first contiguous window of `period` finite samples so leading NaNs are skipped cleanly.
    start = -1
    run = 0
    for i in range(n):
        if math.isfinite(x[i]):
            run += 1
            if run == period:
                start = i
                break
        else:
            run = 0
    if start < 0:
        return out
    prev = float(np.mean(x[start - period + 1 : start + 1]))
    out[start] = prev
    for i in range(start + 1, n):
        val = float(x[i])
        if math.isfinite(val):
            prev = alpha * val + (1.0 - alpha) * prev
        out[i] = prev
    return out


def true_range(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    """Bar True Range."""
    h = np.asarray(high, dtype=float)
    lo = np.asarray(low, dtype=float)
    c = np.asarray(close, dtype=float)
    n = len(c)
    tr = np.empty(n, dtype=float)
    if n == 0:
        return tr
    tr[0] = h[0] - lo[0]
    if n > 1:
        hl = h[1:] - lo[1:]
        hc = np.abs(h[1:] - c[:-1])
        lc = np.abs(lo[1:] - c[:-1])
        tr[1:] = np.maximum(hl, np.maximum(hc, lc))
    return tr


def atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> np.ndarray:
    """Wilder's Average True Range, SMA-seeded at index ``period - 1``."""
    if period <= 0:
        raise ValueError("period must be positive")
    n = len(close)
    out = np.full(n, np.nan, dtype=float)
    if n < period:
        return out
    tr = true_range(high, low, close)
    prev = float(np.mean(tr[:period]))
    out[period - 1] = prev
    for i in range(period, n):
        prev = (prev * (period - 1) + float(tr[i])) / period
        out[i] = prev
    return out


def supertrend(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    period: int = 10,
    mult: float = 3.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Causal Supertrend returning ``(line, direction)`` where direction is ``1`` (bull) or ``-1`` (bear)."""
    h = np.asarray(high, dtype=float)
    lo = np.asarray(low, dtype=float)
    c = np.asarray(close, dtype=float)
    n = len(c)
    line = np.full(n, np.nan, dtype=float)
    direction = np.zeros(n, dtype=np.int8)
    atr_arr = atr(h, lo, c, period)
    i0 = period - 1
    if n <= i0 or not math.isfinite(atr_arr[i0]):
        return line, direction

    hl2 = 0.5 * (h + lo)
    basic_ub = hl2 + mult * atr_arr
    basic_lb = hl2 - mult * atr_arr

    final_ub = float(basic_ub[i0])
    final_lb = float(basic_lb[i0])
    dir_cur = 1 if c[i0] >= hl2[i0] else -1
    direction[i0] = dir_cur
    line[i0] = final_lb if dir_cur == 1 else final_ub

    for i in range(i0 + 1, n):
        bu = float(basic_ub[i])
        bl = float(basic_lb[i])
        prev_c = float(c[i - 1])
        cur_c = float(c[i])
        final_ub = bu if (bu < final_ub or prev_c > final_ub) else final_ub
        final_lb = bl if (bl > final_lb or prev_c < final_lb) else final_lb
        if dir_cur == 1:
            if cur_c < final_lb:
                dir_cur = -1
                line[i] = final_ub
            else:
                line[i] = final_lb
        else:
            if cur_c > final_ub:
                dir_cur = 1
                line[i] = final_lb
            else:
                line[i] = final_ub
        direction[i] = dir_cur
    return line, direction


@dataclass
class _SymbolSnap:
    """Last processed bar state so sequential daily views update in O(1) without reading past t."""

    t: int
    day: object
    high: float
    low: float
    close: float
    volume: float
    ema20: float
    ema50: float
    atr14: float
    st_atr: float
    st_ub: float
    st_lb: float
    st_line: float
    st_dir: int
    prev_st_dir: int
    ad_val: float
    ad_hist: list[float]


class CausalSwingTracker:
    """Per-symbol incremental indicator tracker for O(1) sequential ``DailyView`` evaluation.

    Never reads beyond ``view.t``. Whenever ``view.t != prev_t + 1`` or the prior bar changed,
    recomputes strictly from ``0..view.t`` on ``view`` alone.
    """

    def __init__(
        self,
        st_period: int = 10,
        st_mult: float = 3.0,
        ema_fast: int = 20,
        ema_slow: int = 50,
    ) -> None:
        self.st_period = st_period
        self.st_mult = st_mult
        self.ema_fast = ema_fast
        self.ema_slow = ema_slow
        self._snaps: dict[str, _SymbolSnap] = {}

    def _step_from_scratch(self, v: DailyView) -> _SymbolSnap:
        t = v.t
        c = v.close
        h = v.high
        lo = v.low
        vol = v.volume
        e20 = ema(c, self.ema_fast)
        e50 = ema(c, self.ema_slow)
        a14 = atr(h, lo, c, 14)
        st_a = atr(h, lo, c, self.st_period)

        # Compute Supertrend bands explicitly so we retain final_ub / final_lb for subsequent 1-bar updates.
        i0 = self.st_period - 1
        st_ub = math.nan
        st_lb = math.nan
        st_line = math.nan
        st_dir = 0
        prev_st_dir = 0
        if t >= i0 and math.isfinite(st_a[i0]):
            hl2 = 0.5 * (h + lo)
            st_ub = float(hl2[i0] + self.st_mult * st_a[i0])
            st_lb = float(hl2[i0] - self.st_mult * st_a[i0])
            st_dir = 1 if c[i0] >= hl2[i0] else -1
            st_line = st_lb if st_dir == 1 else st_ub
            for i in range(i0 + 1, t + 1):
                prev_st_dir = st_dir
                bu = float(hl2[i] + self.st_mult * st_a[i])
                bl = float(hl2[i] - self.st_mult * st_a[i])
                prev_c = float(c[i - 1])
                cur_c = float(c[i])
                if bu < st_ub or prev_c > st_ub:
                    st_ub = bu
                if bl > st_lb or prev_c < st_lb:
                    st_lb = bl
                if st_dir == 1:
                    if cur_c < st_lb:
                        st_dir = -1
                        st_line = st_ub
                    else:
                        st_line = st_lb
                else:
                    if cur_c > st_ub:
                        st_dir = 1
                        st_line = st_lb
                    else:
                        st_line = st_ub

        ad_arr = ad_line(h, lo, c, vol)
        keep = min(len(ad_arr), 120)
        snap = _SymbolSnap(
            t=t,
            day=v.dates[t],
            high=float(h[t]),
            low=float(lo[t]),
            close=float(c[t]),
            volume=float(vol[t]) if math.isfinite(vol[t]) else 0.0,
            ema20=float(e20[t]),
            ema50=float(e50[t]),
            atr14=float(a14[t]),
            st_atr=float(st_a[t]),
            st_ub=st_ub,
            st_lb=st_lb,
            st_line=st_line,
            st_dir=st_dir,
            prev_st_dir=prev_st_dir,
            ad_val=float(ad_arr[t]),
            ad_hist=ad_arr[-keep:].tolist(),
        )
        self._snaps[v.symbol] = snap
        return snap

    def update(self, v: DailyView) -> _SymbolSnap:
        t = v.t
        s = self._snaps.get(v.symbol)
        if s is not None and t == s.t and v.dates[t] == s.day:
            vol_cur = float(v.volume[t]) if math.isfinite(v.volume[t]) else 0.0
            if (
                math.isclose(float(v.close[t]), s.close, rel_tol=0.0, abs_tol=1e-12)
                and math.isclose(float(v.high[t]), s.high, rel_tol=0.0, abs_tol=1e-12)
                and math.isclose(float(v.low[t]), s.low, rel_tol=0.0, abs_tol=1e-12)
                and math.isclose(vol_cur, s.volume, rel_tol=0.0, abs_tol=1e-12)
            ):
                return s
        if (
            s is None
            or t != s.t + 1
            or t == 0
            or v.dates[t - 1] != s.day
            or not math.isclose(float(v.close[t - 1]), s.close, rel_tol=0.0, abs_tol=1e-12)
            or not math.isfinite(s.ema20)
            or not math.isfinite(s.ema50)
            or not math.isfinite(s.atr14)
            or not math.isfinite(s.st_atr)
            or s.st_dir == 0
        ):
            return self._step_from_scratch(v)

        hi = float(v.high[t])
        lo = float(v.low[t])
        cur_c = float(v.close[t])
        prev_c = s.close
        vol_t = float(v.volume[t]) if math.isfinite(v.volume[t]) else 0.0

        alpha20 = 2.0 / (self.ema_fast + 1.0)
        alpha50 = 2.0 / (self.ema_slow + 1.0)
        e20 = alpha20 * cur_c + (1.0 - alpha20) * s.ema20 if math.isfinite(cur_c) else s.ema20
        e50 = alpha50 * cur_c + (1.0 - alpha50) * s.ema50 if math.isfinite(cur_c) else s.ema50

        tr = max(hi - lo, abs(hi - prev_c), abs(lo - prev_c))
        a14 = (s.atr14 * 13.0 + tr) / 14.0
        st_a = (s.st_atr * (self.st_period - 1) + tr) / self.st_period

        hl2 = 0.5 * (hi + lo)
        bu = hl2 + self.st_mult * st_a
        bl = hl2 - self.st_mult * st_a
        st_ub = bu if (bu < s.st_ub or prev_c > s.st_ub) else s.st_ub
        st_lb = bl if (bl > s.st_lb or prev_c < s.st_lb) else s.st_lb
        prev_st_dir = s.st_dir
        if s.st_dir == 1:
            if cur_c < st_lb:
                st_dir = -1
                st_line = st_ub
            else:
                st_dir = 1
                st_line = st_lb
        else:
            if cur_c > st_ub:
                st_dir = 1
                st_line = st_lb
            else:
                st_dir = -1
                st_line = st_ub

        span = hi - lo
        clv_t = ((cur_c - lo) - (hi - cur_c)) / span if span > 0.0 else 0.0
        ad_val = s.ad_val + (clv_t * vol_t if math.isfinite(clv_t) else 0.0)
        ad_hist = (s.ad_hist + [ad_val])[-120:]

        snap = _SymbolSnap(
            t=t,
            day=v.dates[t],
            high=hi,
            low=lo,
            close=cur_c,
            volume=vol_t,
            ema20=e20,
            ema50=e50,
            atr14=a14,
            st_atr=st_a,
            st_ub=st_ub,
            st_lb=st_lb,
            st_line=st_line,
            st_dir=st_dir,
            prev_st_dir=prev_st_dir,
            ad_val=ad_val,
            ad_hist=ad_hist,
        )
        self._snaps[v.symbol] = snap
        return snap
