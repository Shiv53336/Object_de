"""Event features (T24 design section 3). Every value is known at the close of the trigger bar.

Directional features are **side-adjusted**: positive means "in the trade's direction" (for a short,
a price below VWAP gives a positive `vwap_dist_atr`). That lets one model learn from both sides.
End-of-day values (`day_type`, `day_range_pct`) and the trap diagnostics are never used: they
would leak the outcome (PLAN 5.4).
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from trademind.services.feature_engine.context import clean
from trademind.services.strategy_engine.view import DayFrames
from trademind.shared.enums import Side

# Session-start and selection-time tags known at any event (all events are at or after 09:30).
EVENT_TAGS = ("gap_bucket", "vol_regime", "is_expiry_day", "market_regime", "or_width_bucket")
LEAKY = ("day_type", "day_range_pct", "post_exit_mfe_r", "target_hit_after_stop")


def daily_features(daily: pd.DataFrame) -> pd.DataFrame:
    """Per session date, from previous sessions only: returns over 5 and 20 sessions and the
    previous close against its 20- and 50-session averages."""
    c = daily["close"].astype("float64")
    prev = c.shift(1)
    out = pd.DataFrame(index=daily.index)
    out["ret_5d"] = prev / c.shift(6) - 1
    out["ret_20d"] = prev / c.shift(21) - 1
    out["prev_close_vs_sma20"] = prev / c.rolling(20, min_periods=20).mean().shift(1) - 1
    out["prev_close_vs_sma50"] = prev / c.rolling(50, min_periods=50).mean().shift(1) - 1
    return out


def cum_volume_rvol(base: pd.DataFrame, open_hhmm: tuple[int, int], lookback: int = 20,
                    min_sessions: int = 10) -> pd.DataFrame:
    """Rows: session date; columns: minute of the session (0 = 09:15). Cumulative volume today up
    to and including that minute, over the mean of the same value on the previous `lookback`
    sessions (at least `min_sessions`). Missing minutes carry the cumulative volume forward."""
    if base.empty:
        return pd.DataFrame()
    day = base["ts"].dt.date
    day_open = base["ts"].dt.normalize() + pd.Timedelta(hours=open_hhmm[0], minutes=open_hhmm[1])
    minute = ((base["ts"] - day_open) / pd.Timedelta(minutes=1)).astype(int)
    piv = pd.DataFrame({"day": day, "m": minute, "v": base["volume"].astype("float64")}) \
        .pivot_table(index="day", columns="m", values="v", aggfunc="sum")
    piv = piv.reindex(columns=range(int(minute.max()) + 1))
    cum = piv.fillna(0.0).cumsum(axis=1)
    mean = cum.rolling(lookback, min_periods=min_sessions).mean().shift(1)
    return cum / mean.where(mean > 0)


def _sgn(side: Side) -> float:
    return 1.0 if side == Side.LONG else -1.0


def _ratio(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or b == 0 or not math.isfinite(b):
        return None
    return a / b


def event_features(
    rec: dict,
    fr: DayFrames,
    market: DayFrames | None,
    daily_row: pd.Series | None,
    cvr: pd.DataFrame | None,
    or_rank: int | None,
    events_before: int,
) -> dict:
    """Features for one journalled signal record at the close of its trigger bar."""
    side = Side(rec["side"])
    s = _sgn(side)
    minutes = int(rec["timeframe"].removesuffix("minute"))
    t: pd.Timestamp = rec["ts"]
    close_time = t + pd.Timedelta(minutes=minutes)
    f = dict(rec["features"])
    close, atr, vwap = f.get("close"), f.get("atr14"), f.get("vwap")

    tf = fr.tf[minutes]
    bar = tf[tf["ts"] == t].iloc[0]
    base = fr.base.iloc[: fr.base_count_before(close_time)]
    last = base.iloc[-1]
    orng = fr.opening_range(15)
    since_open = (close_time - fr.open_ts) / pd.Timedelta(minutes=1)

    out: dict = {
        "minutes_since_open": since_open,
        "weekday": t.weekday(),
        "events_before": events_before,
        # setup shape
        "or_width_pct": None if orng is None else (orng.high - orng.low) / ((orng.high + orng.low) / 2) * 100,
        "opening_dir_agrees": None if orng is None or orng.close == orng.open
        else (orng.close > orng.open) == (side == Side.LONG),
        "bar_range_atr": _ratio(float(bar["high"] - bar["low"]), atr),
        "bar_close_loc": None if bar["high"] == bar["low"] else
        ((bar["close"] - bar["low"]) if side == Side.LONG else (bar["high"] - bar["close"]))
        / (bar["high"] - bar["low"]),
        "stop_dist_atr": _ratio(abs(close - rec["stop"]), atr) if close is not None else None,
        # levels, in atr14 units
        "vwap_dist_atr": None if vwap is None or close is None else _ratio(s * (close - vwap), atr),
        "prev_high_dist_atr": None if fr.ctx.prev_day_high is None or close is None
        else _ratio(close - fr.ctx.prev_day_high, atr),
        "prev_low_dist_atr": None if fr.ctx.prev_day_low is None or close is None
        else _ratio(close - fr.ctx.prev_day_low, atr),
        "day_high_dist_atr": None if close is None else _ratio(float(last["day_high"]) - close, atr),
        "day_low_dist_atr": None if close is None else _ratio(close - float(last["day_low"]), atr),
        # volume
        "in_play": bool(fr.ctx.in_play),
        "or_rvol_rank": or_rank,
        "cum_vol_rvol": None,
        # trend
        "ret_since_open": s * (float(last["close"]) / fr.ctx.first_open - 1),
        "trend_15m_agrees": _agrees(f.get("trend_15m"), side),
        "trend_60m_agrees": _agrees(f.get("trend_60m"), side),
        "daily_trend_agrees": _agrees(f.get("daily_trend"), side),
        "market_agrees": None if f.get("market_above_vwap") is None
        else f["market_above_vwap"] == (side == Side.LONG),
        "gap_pct_side": None if f.get("gap_pct") is None else s * f["gap_pct"],
    }
    if cvr is not None and fr.ctx.day in cvr.index:
        m = int(since_open) - 1
        if 0 <= m < cvr.shape[1]:
            out["cum_vol_rvol"] = clean(cvr.at[fr.ctx.day, m])
    for k in ("ret_5d", "ret_20d", "prev_close_vs_sma20", "prev_close_vs_sma50"):
        v = None if daily_row is None else clean(daily_row.get(k))
        out[k] = v
        out[f"{k}_side"] = None if v is None else s * v
    if market is not None:
        mb = market.base.iloc[: market.base_count_before(close_time)]
        m_ret = float(mb["close"].iloc[-1]) / market.ctx.first_open - 1 if len(mb) else None
        out["nifty_ret_since_open"] = m_ret
        out["nifty_gap_pct"] = market.ctx.gap_pct
        out["rel_ret_since_open"] = None if m_ret is None else \
            out["ret_since_open"] - s * m_ret
    else:
        out["nifty_ret_since_open"] = out["nifty_gap_pct"] = out["rel_ret_since_open"] = None
    for k in EVENT_TAGS:
        v = fr.ctx.tags.get(k)
        out[k] = None if v is None or (isinstance(v, float) and np.isnan(v)) else v
    return {**{k: v for k, v in f.items() if k not in LEAKY}, **out}


def _agrees(trend: object, side: Side) -> bool | None:
    if trend not in ("up", "down"):
        return None
    return (trend == "up") == (side == Side.LONG)
