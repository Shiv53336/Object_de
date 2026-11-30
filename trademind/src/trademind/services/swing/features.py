"""Daily features for swing strategies (STRATEGIES D.1, T18). Every value at row t uses rows up to
and including t only (PLAN 5.4): plain trailing rolling windows, NaN until the window is full."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

FEATURES = ("sma50", "sma150", "sma200", "high_252", "low_252", "vol_sma50")


def daily_features(bars: pd.DataFrame) -> pd.DataFrame:
    """Adds the D.1 features to daily bars (columns ts, open, high, low, close, volume)."""
    out = bars.reset_index(drop=True).copy()
    c = out["close"].astype(float)
    out["sma50"] = c.rolling(50, min_periods=50).mean()
    out["sma150"] = c.rolling(150, min_periods=150).mean()
    out["sma200"] = c.rolling(200, min_periods=200).mean()
    out["high_252"] = out["high"].astype(float).rolling(252, min_periods=252).max()
    out["low_252"] = out["low"].astype(float).rolling(252, min_periods=252).min()
    out["vol_sma50"] = out["volume"].astype(float).rolling(50, min_periods=50).mean()
    return out


def regime_tag(close: float, sma50: float, sma200: float) -> str:
    """Daily market regime on the regime symbol: the trend template's ordering, nothing fitted."""
    if not all(np.isfinite(x) for x in (close, sma50, sma200)):
        return "UNCLASSIFIED"
    if close > sma50 > sma200:
        return "BULL"
    if close < sma50 < sma200:
        return "BEAR"
    return "SIDEWAYS"


@dataclass(frozen=True)
class DailyView:
    """One symbol's history up to and including session `t` (the last row). Arrays are read-only
    views ending at t, so a strategy cannot look ahead."""

    symbol: str
    dates: np.ndarray
    ts: pd.Timestamp
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    volume: np.ndarray
    f: dict[str, np.ndarray]

    @property
    def t(self) -> int:
        return len(self.close) - 1

    @property
    def day(self) -> date:
        return self.dates[-1]


class DailyHistory:
    """A symbol's full daily history with features, sliced into DailyViews by date."""

    def __init__(self, symbol: str, bars: pd.DataFrame) -> None:
        df = daily_features(bars)
        self.symbol = symbol
        self.ts = df["ts"].reset_index(drop=True)
        self.dates = np.array([x.date() for x in self.ts], dtype=object)
        self.index = {d: i for i, d in enumerate(self.dates)}
        cols = ("open", "high", "low", "close", "volume", *FEATURES)
        self._a = {k: df[k].to_numpy(dtype=float).copy() for k in cols}
        for a in self._a.values():
            a.setflags(write=False)

    def row(self, day: date) -> int | None:
        return self.index.get(day)

    def bar(self, i: int) -> tuple[float, float, float, float]:
        a = self._a
        return a["open"][i], a["high"][i], a["low"][i], a["close"][i]

    def view(self, i: int) -> DailyView:
        a, s = self._a, slice(0, i + 1)
        return DailyView(self.symbol, self.dates[s], self.ts[i], a["open"][s], a["high"][s], a["low"][s],
                         a["close"][s], a["volume"][s], {k: a[k][s] for k in FEATURES})
