"""STRATEGIES Part F v1: event detectors for the T24 table (D38).

A detector is a setup's trigger without the hand-set filters. It runs through the normal engine
like a Part C strategy, but it is never promoted, sent to the holdout or written to the ledger, so
detectors live in their own registry, apart from `strategy_engine.registry`.
"""

from __future__ import annotations

from datetime import time
from typing import ClassVar

import pandas as pd

from trademind.services.feature_engine.context import clean
from trademind.services.strategy_engine.base import Strategy, StrategyParams, within_risk
from trademind.services.strategy_engine.view import BarView, OpeningRange
from trademind.shared.enums import Side
from trademind.shared.exceptions import ConfigError
from trademind.shared.models import Signal

WINDOW_START = time(9, 30)
WINDOW_END = time(14, 30)
OR_MINUTES = 15
MIN_RISK_PCT = 0.15
MAX_RISK_PCT = 1.0
TARGET_R = 2.0
SIDES = (Side.LONG, Side.SHORT)

_DETECTORS: dict[str, type[Detector]] = {}


def register_detector(cls: type[Detector]) -> type[Detector]:
    if cls.id in _DETECTORS and _DETECTORS[cls.id] is not cls:
        raise ValueError(f"duplicate detector id {cls.id}")
    _DETECTORS[cls.id] = cls
    return cls


def available_detectors() -> list[str]:
    return sorted(_DETECTORS)


def build_detectors(ids: list[str] | None = None,
                    timeframes: tuple[str, ...] = ("5minute", "15minute")) -> list[Detector]:
    """One instance per detector and timeframe, sorted by instance id."""
    wanted = available_detectors() if ids is None else ids
    unknown = sorted(set(wanted) - set(_DETECTORS))
    if unknown:
        raise ConfigError(f"unknown detectors: {unknown}; available: {available_detectors()}")
    out = [_DETECTORS[d](tf) for d in wanted for tf in timeframes]
    return sorted(out, key=lambda x: x.instance_id)


def in_window(view: BarView) -> bool:
    return WINDOW_START <= view.now.time() < WINDOW_END


def beyond(close: float, level: float, side: Side) -> bool:
    return close > level if side == Side.LONG else close < level


def opening_dir(orng: OpeningRange) -> str:
    return "up" if orng.close > orng.open else "down" if orng.close < orng.open else "flat"


def or_width_pct(orng: OpeningRange) -> float:
    return (orng.high - orng.low) / ((orng.high + orng.low) / 2) * 100


def grid_index(view: BarView, ts: pd.Timestamp) -> int:
    return int((ts - view.frames.open_ts) / pd.Timedelta(minutes=view.minutes))


class Detector(Strategy):
    """Shared Part F rules: stocks only, both sides, one event per side per symbol per session."""

    scope = "stocks"
    version = "1"
    Params: ClassVar[type[StrategyParams]] = StrategyParams

    def __init__(self, timeframe: str, params: dict | None = None) -> None:
        super().__init__(timeframe, params)
        self._used: set[tuple[str, Side]] = set()

    def on_day_start(self, day) -> None:  # type: ignore[no-untyped-def]
        super().on_day_start(day)
        self._used = set()

    def used(self, symbol: str, side: Side) -> bool:
        return (symbol, side) in self._used

    def event(self, view: BarView, side: Side, stop: float, reason: str, extra: dict) -> Signal | None:
        """The signal if the risk bounds hold; the side is used up only when an event is emitted."""
        close = float(view.bar["close"])
        if not within_risk(close, stop, MIN_RISK_PCT, MAX_RISK_PCT):
            return None
        r = close - stop
        target = close + TARGET_R * r
        self._used.add((view.symbol, side))
        return self.signal(view, side, stop, target, reason, extra)

    def on_bar(self, view: BarView) -> list[Signal]:
        if not in_window(view):
            return []
        out = []
        for side in SIDES:
            if not self.used(view.symbol, side):
                sig = self.detect(view, side)
                if sig is not None:
                    out.append(sig)
        return out

    def detect(self, view: BarView, side: Side) -> Signal | None:
        raise NotImplementedError


@register_detector
class OrbBreak(Detector):
    """F.1: the first close beyond the 15-minute opening range."""

    id = "orb_break"

    def detect(self, view: BarView, side: Side) -> Signal | None:
        orng = view.opening_range(OR_MINUTES)
        if orng is None:
            return None
        long = side == Side.LONG
        level = orng.high if long else orng.low
        if not beyond(float(view.bar["close"]), level, side):
            return None
        # 2. first close beyond the level since or_end; if that first bar failed, the side is gone
        if any(b["ts"] >= orng.end and beyond(b["close"], level, side) for b in view.history[:-1]):
            return None
        stop = orng.low if long else orng.high
        extra = {"or_high": orng.high, "or_low": orng.low, "or_width_pct": or_width_pct(orng),
                 "opening_dir": opening_dir(orng)}
        return self.event(view, side, stop, f"OR break {'up' if long else 'down'} {level:.2f}", extra)


@register_detector
class RangeBreak(Detector):
    """F.2: three tightening 4-bar blocks, then a close beyond the consolidation."""

    id = "range_break"
    BLOCK = 4
    BLOCKS = 3

    def detect(self, view: BarView, side: Side) -> Signal | None:
        n = self.BLOCK * self.BLOCKS
        step = pd.Timedelta(minutes=view.minutes)
        by_ts = {b["ts"]: b for b in view.history[:-1]}
        base = [by_ts.get(view.now - step * (n - k)) for k in range(n)]
        if any(b is None for b in base):
            return None
        blocks = [base[k * self.BLOCK:(k + 1) * self.BLOCK] for k in range(self.BLOCKS)]
        ranges = [max(b["high"] for b in blk) - min(b["low"] for b in blk) for blk in blocks]
        # 2. each block tighter than the one before; 3. last at most half the first
        if not (ranges[2] < ranges[1] < ranges[0]) or ranges[2] > 0.5 * ranges[0]:
            return None
        long = side == Side.LONG
        pivot = max(b["high"] for b in base) if long else min(b["low"] for b in base)
        close = float(view.bar["close"])
        if not beyond(close, pivot, side):
            return None
        stop = min(b["low"] for b in blocks[2]) if long else max(b["high"] for b in blocks[2])
        rvols = [clean(b.get("tod_rvol")) for b in blocks[2]]
        last_vwap = clean(base[-1].get("vwap"))
        extra = {
            "range_1": ranges[0], "range_2": ranges[1], "range_3": ranges[2], "pivot": pivot,
            "base_rvol": None if any(r is None for r in rvols) else sum(rvols) / len(rvols),  # type: ignore[arg-type]
            "trigger_rvol": clean(view.bar.get("tod_rvol")),
            "base_above_vwap": None if last_vwap is None else bool(base[-1]["close"] > last_vwap),
        }
        return self.event(view, side, stop, f"range break {'up' if long else 'down'} {pivot:.2f}", extra)


@register_detector
class PrevDayBreak(Detector):
    """F.3: the first close today beyond the previous session's high (low)."""

    id = "prev_day_break"
    STOP_BARS = 3

    def detect(self, view: BarView, side: Side) -> Signal | None:
        long = side == Side.LONG
        level = view.day.prev_day_high if long else view.day.prev_day_low
        if level is None:
            return None
        close = float(view.bar["close"])
        if not beyond(close, level, side):
            return None
        # 2. first close beyond the level today, from 09:15: a gap through it is not a breakout
        if any(beyond(b["close"], level, side) for b in view.history[:-1]):
            return None
        lo = view.now - pd.Timedelta(minutes=view.minutes * self.STOP_BARS)
        prior = [b for b in view.history[:-1] if b["ts"] >= lo]
        if not prior:
            return None
        stop = min(b["low"] for b in prior) if long else max(b["high"] for b in prior)
        atr = clean(view.bar.get("atr14"))
        extra = {"level": level, "level_dist_atr": None if not atr else (close - level) / atr}
        return self.event(view, side, stop, f"prev-day {'high' if long else 'low'} {level:.2f}", extra)


@register_detector
class RetestBreak(Detector):
    """F.4: the first opening-range breakout, then a return to the level that holds (H02 entry)."""

    id = "retest_break"
    MAX_RETEST_BARS = 6
    RETEST_ATR = 0.25

    def detect(self, view: BarView, side: Side) -> Signal | None:
        orng = view.opening_range(OR_MINUTES)
        if orng is None:
            return None
        long = side == Side.LONG
        level = orng.high if long else orng.low
        hist = view.history
        # the breakout B: first close beyond the level with open time in [or_end, 14:30), before R
        k_b = next((k for k, b in enumerate(hist[:-1])
                    if b["ts"] >= orng.end and b["ts"].time() < WINDOW_END
                    and beyond(b["close"], level, side)), None)
        if k_b is None:
            return None
        b_bar, r_bar = hist[k_b], hist[-1]
        # 1. R within max_retest_bars of B on the timeframe grid (the window is checked by on_bar)
        gap = grid_index(view, r_bar["ts"]) - grid_index(view, b_bar["ts"])
        if not 1 <= gap <= self.MAX_RETEST_BARS:
            return None
        # cancelled by any close back through the level after B, R included
        after = hist[k_b + 1:]
        if any((b["close"] < level) if long else (b["close"] > level) for b in after):
            return None
        close = float(r_bar["close"])
        atr = clean(r_bar.get("atr14"))
        if atr is None:
            return None
        # 2. came back to the level; 3. held it
        touched = r_bar["low"] <= level + self.RETEST_ATR * atr if long \
            else r_bar["high"] >= level - self.RETEST_ATR * atr
        if not touched or not beyond(close, level, side):
            return None
        span = hist[k_b:]
        stop = min(b["low"] for b in span) if long else max(b["high"] for b in span)
        extra = {"level": level, "bars_to_retest": gap, "retest_extreme": stop,
                 "or_width_pct": or_width_pct(orng), "opening_dir": opening_dir(orng)}
        return self.event(view, side, stop, f"retest of {level:.2f} held", extra)
