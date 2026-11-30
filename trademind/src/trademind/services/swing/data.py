"""Daily-bar checks (T18, T21): the bar contract, missing sessions, overnight jumps, and a cross-check
of Kite day candles against days built from 1-minute candles."""

from __future__ import annotations

from datetime import date, time

import numpy as np
import pandas as pd

from trademind.services.market_data.adjust import JUMP_THRESHOLD
from trademind.shared.clock import IST


def validate_daily(df: pd.DataFrame, sessions: list[date] | None = None) -> list[str]:
    """Problems with a symbol's daily bars. Lines starting with `info:` are not failures.
    `sessions`: the regime symbol's trading days, to find days this symbol is missing."""
    if df.empty:
        return ["no bars"]
    out = []
    ts = df["ts"].dt.tz_convert(IST)
    days = ts.dt.date
    if days.duplicated().any():
        out.append(f"{int(days.duplicated().sum())} duplicate days")
    o, h, lo, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    bad = ~np.isfinite(o + h + lo + c) | (h < np.maximum(o, c)) | (lo > np.minimum(o, c)) | (lo <= 0)
    if bad.any():
        out.append(f"{int(bad.sum())} bars break high >= max(open, close) >= min(open, close) >= low > 0")
    if (df["volume"] < 0).any():
        out.append("negative volume")
    prev = np.r_[np.nan, c[:-1]]
    with np.errstate(invalid="ignore", divide="ignore"):
        ratio = o / prev
    for d, r in zip(days, ratio, strict=True):
        if np.isfinite(r) and abs(r - 1) > JUMP_THRESHOLD:
            out.append(f"jump on {d}: open / previous close = {r:.2f}. Kite day candles are adjusted, so "
                       "check it is a real move; never add it to corporate_actions.yaml (D34)")
    if sessions:
        have = set(days)
        first, last = min(have), max(have)
        missing = [d for d in sessions if first <= d <= last and d not in have]
        if missing:
            out.append(f"info: {len(missing)} sessions missing between {first} and {last} "
                       f"(first: {', '.join(str(d) for d in missing[:3])})")
    return out


def daily_from_minutes(minutes: pd.DataFrame) -> pd.DataFrame:
    """Daily OHLCV aggregated from 1-minute bars, one row per session, with `last` = the time of the
    session's last minute bar."""
    cols = ["day", "open", "high", "low", "close", "volume", "last"]
    if minutes.empty:
        return pd.DataFrame(columns=cols)
    local = minutes["ts"].dt.tz_convert(IST)
    m = minutes.assign(day=local.dt.date, tod=local.dt.time)
    g = m.groupby("day", sort=True)
    return pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                         "close": g["close"].last(), "volume": g["volume"].sum(),
                         "last": g["tod"].max()}).reset_index()


def crosscheck(day_bars: pd.DataFrame, minute_bars: pd.DataFrame, tick: float = 0.05,
               volume_tol: float = 0.01, max_price_share: float = 0.02,
               full_until: time = time(15, 29)) -> list[str]:
    """Kite's day candles against days built from 1-minute candles (T18). Checked on real data
    2026-11-30: open, high and low agree within a tick on 98-99% of days; the day's volume is never
    below the 1-minute sum but usually 0.5-3% above it (pre-open and closing sessions are not in
    minute candles); the close differs most days (NSE's official close is a 30-minute average).

    So: a day whose volume is below the 1-minute sum by more than `volume_tol` is a problem; open,
    high or low off by more than a tick is a problem only on more than `max_price_share` of days.
    Only complete minute sessions are compared (last bar at `full_until`): stock minute candles end
    at 15:14 from 2026-08-03, and a high or low made after that is missing from the aggregate.
    Everything else is `info:`."""
    agg = daily_from_minutes(minute_bars).set_index("day")
    d = day_bars.assign(day=day_bars["ts"].dt.tz_convert(IST).dt.date).set_index("day")
    both = sorted(set(agg.index) & set(d.index))
    common = [x for x in both if agg.loc[x, "last"] >= full_until]
    if not common:
        return ["info: no complete days in common"]
    out, price_days, close_diff, excess = [], [], 0, []
    for day in common:
        a, k = agg.loc[day], d.loc[day]
        bad = [f for f in ("open", "high", "low") if abs(float(a[f]) - float(k[f])) > tick + 1e-9]
        if bad:
            price_days.append(f"{day}: {', '.join(bad)}")
        kv, av = float(k["volume"]), float(a["volume"])
        if av > 0 and kv < av * (1 - volume_tol):
            out.append(f"{day}: day volume {kv:.0f} below the 1-minute sum {av:.0f}")
        elif av > 0 and kv > 0:
            excess.append(kv / av - 1)
        if abs(float(a["close"]) - float(k["close"])) > tick + 1e-9:
            close_diff += 1
    if len(price_days) > max_price_share * len(common):
        out += price_days
    elif price_days:
        out.append(f"info: open/high/low off by more than a tick on {len(price_days)} of {len(common)} days "
                   f"(first: {price_days[0]})")
    if excess:
        out.append(f"info: day volume above the 1-minute sum by {float(np.median(excess)):.1%} (median)")
    if close_diff:
        out.append(f"info: close differs on {close_diff} of {len(common)} days "
                   "(official close vs last trade)")
    if len(common) < len(both):
        skipped = len(both) - len(common)
        out.append(f"info: {skipped} days skipped: minute data ends before {full_until:%H:%M}")
    return out
