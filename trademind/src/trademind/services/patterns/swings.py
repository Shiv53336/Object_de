"""Swing points: where price turned, the way a trader marks a chart (T26 step 1).

A zigzag on high and low: a swing high is confirmed when price falls from the highest high since
the last swing low by at least `atr_mult` times the ATR of the confirming bar; a swing low
mirrors it. Thresholds in ATR adapt to each stock's normal range.

Every pivot carries `confirmed`: the bar at whose close it became known. Anything that uses
pivots for a decision on bar i may only use pivots with `confirmed <= i` (PLAN 5.4); the pivots
confirmed by bar i are the same whether the data ends at i or runs on.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

ATR_MULT = 2.0
ATR_DAYS = 14


@dataclass(frozen=True, slots=True)
class Pivot:
    kind: str  # "H" (swing high) or "L" (swing low)
    i: int  # bar of the extreme
    price: float
    confirmed: int  # bar whose close confirmed it
    label: str = ""  # HH / LH for highs, HL / LL for lows, vs the previous pivot of the same kind


def atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, days: int = ATR_DAYS) -> np.ndarray:
    """Simple mean of true range over `days` bars, known at each bar's close; NaN before."""
    prev = np.r_[np.nan, close[:-1]]
    tr = np.fmax(high - low, np.fmax(np.abs(high - prev), np.abs(low - prev)))
    tr[0] = high[0] - low[0]
    return pd.Series(tr).rolling(days, min_periods=days).mean().to_numpy()


def find_swings(
    high: np.ndarray, low: np.ndarray, close: np.ndarray, atr_mult: float = ATR_MULT
) -> list[Pivot]:
    """Confirmed swing pivots, alternating H and L, in order."""
    a = atr(high, low, close)
    raw: list[tuple[str, int, float, int]] = []
    mode = None  # None until the first swing; then "up" or "down"
    hi_i = lo_i = 0
    for j in range(len(high)):
        # running extremes: highest high since the last confirmed low, lowest low since the last
        # confirmed high (before the first swing, both since the start)
        if high[j] > high[hi_i]:
            hi_i = j
        if low[j] < low[lo_i]:
            lo_i = j
        thr = atr_mult * a[j]
        if not np.isfinite(thr):
            continue
        # A bar that makes the extreme can't also confirm it: the order of its high and low is unknown.
        top = mode != "down" and hi_i < j and high[hi_i] - low[j] >= thr
        bottom = mode != "up" and lo_i < j and high[j] - low[lo_i] >= thr
        if top and bottom:  # only possible before the first swing
            top = hi_i < lo_i  # the earlier extreme is the first pivot
            bottom = not top
        if top:
            raw.append(("H", hi_i, float(high[hi_i]), j))
            mode, lo_i = "down", j
        elif bottom:
            raw.append(("L", lo_i, float(low[lo_i]), j))
            mode, hi_i = "up", j
    return _label(raw)


def _label(raw: list[tuple[str, int, float, int]]) -> list[Pivot]:
    out: list[Pivot] = []
    last: dict[str, float] = {}
    for kind, i, price, conf in raw:
        prev = last.get(kind)
        if prev is None:
            label = ""
        elif kind == "H":
            label = "HH" if price > prev else "LH"
        else:
            label = "HL" if price > prev else "LL"
        last[kind] = price
        out.append(Pivot(kind, i, price, conf, label))
    return out


def swings_frame(daily: pd.DataFrame, atr_mult: float = ATR_MULT) -> pd.DataFrame:
    """Pivots of a daily frame (ts, open, high, low, close) as a table with dates."""
    h, lo, c = (daily[k].to_numpy(dtype=float) for k in ("high", "low", "close"))
    piv = find_swings(h, lo, c, atr_mult)
    ts = daily["ts"].reset_index(drop=True)
    return pd.DataFrame(
        {
            "kind": [p.kind for p in piv],
            "date": [ts[p.i] for p in piv],
            "price": [p.price for p in piv],
            "label": [p.label for p in piv],
            "confirmed": [ts[p.confirmed] for p in piv],
            "i": [p.i for p in piv],
            "confirmed_i": [p.confirmed for p in piv],
        }
    )
