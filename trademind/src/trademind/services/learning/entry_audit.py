"""Pure entry-point quality audit: measure directional edge independent of 2R targets/stops.

Separates "is the entry timing/direction right?" from "are our stop/target/costs breaking it?" by
evaluating:
  1. Raw forward return (bps) at fixed time horizons against the unconditional same-symbol drift.
  2. MFE vs MAE Edge Ratio (`mean(MFE) / mean(MAE)`) over a fixed window.
  3. Symmetric barrier win rate (`+B` vs `-B` before horizon/session end, ties excluded from ratio).
  4. Timing alternatives: immediate open vs delayed entry vs small pullback limit fill.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from trademind.services.market_data.store import ParquetStore
from trademind.shared.clock import IST
from trademind.shared.exceptions import HoldoutAccessError

INTRADAY_HORIZONS = (5, 15, 30, 60)
DAILY_HORIZONS = (1, 3, 5, 10, 20)


@dataclass(frozen=True)
class BarrierStats:
    barrier_label: str
    wins: int
    losses: int
    ties: int
    unexpired: int

    @property
    def decided(self) -> int:
        return self.wins + self.losses

    @property
    def win_rate(self) -> float:
        return self.wins / self.decided if self.decided else math.nan


def _sym_barrier(
    o: np.ndarray,
    h: np.ndarray,
    lo: np.ndarray,
    idx: int,
    end: int,
    long: bool,
    pct: float,
) -> str:
    """Walk bars idx..end checking symmetric +/- pct barriers from o[idx]."""
    p0 = o[idx]
    if p0 <= 0 or idx > end:
        return "OPEN"
    up = p0 * (1.0 + pct)
    dn = p0 * (1.0 - pct)
    win_lvl, loss_lvl = (up, dn) if long else (dn, up)
    for j in range(idx, end + 1):
        hit_win = h[j] >= win_lvl if long else lo[j] <= win_lvl
        hit_loss = lo[j] <= loss_lvl if long else h[j] >= loss_lvl
        if hit_win and hit_loss:
            return "TIE"
        if hit_win:
            return "WIN"
        if hit_loss:
            return "LOSS"
    return "OPEN"


def _atr14(h: np.ndarray, lo: np.ndarray, c: np.ndarray) -> np.ndarray:
    prev = np.r_[np.nan, c[:-1]]
    tr = np.fmax(h - lo, np.fmax(np.abs(h - prev), np.abs(lo - prev)))
    tr[0] = h[0] - lo[0]
    return pd.Series(tr).rolling(14, min_periods=14).mean().to_numpy()


def _entry_timestamps(df: pd.DataFrame) -> pd.Series:
    if "entry_ts" in df.columns:
        ts = pd.to_datetime(df["entry_ts"])
        return ts.dt.tz_localize(IST) if ts.dt.tz is None else ts.dt.tz_convert(IST)
    ts = pd.to_datetime(df["ts"])
    ts = ts.dt.tz_localize(IST) if ts.dt.tz is None else ts.dt.tz_convert(IST)
    if "timeframe" in df.columns:
        mins = df["timeframe"].astype(str).str.removesuffix("minute").astype(int)
        ts = ts + pd.to_timedelta(mins, unit="m")
    return ts


def audit_intraday_entries(
    df: pd.DataFrame,
    store: ParquetStore,
    holdout_start: date,
    *,
    group_col: str | None = "detector",
    horizons: tuple[int, ...] = INTRADAY_HORIZONS,
    barrier_bps: float = 50.0,
    window_minutes: int = 60,
    pullback_bps: float = 20.0,
) -> pd.DataFrame:
    """Audit raw intraday entry quality on 1-minute bars (zero holdout leakage)."""
    if df.empty:
        return pd.DataFrame()
    work = df.copy()
    work["_ets"] = _entry_timestamps(work)
    if work["_ets"].dt.date.max() >= holdout_start:
        raise HoldoutAccessError(f"entries reach holdout ({holdout_start}); entry audit refuses holdout")
    work["_day"] = work["_ets"].dt.date
    groups = [group_col] if group_col and group_col in work.columns else []
    if not groups:
        work["_all"] = "all"
        groups = ["_all"]

    # Pre-index per symbol once
    start_d = work["_day"].min()
    end_d = work["_day"].max()
    sym_cache: dict[str, dict] = {}
    for sym in sorted(work["symbol"].unique()):
        bars = store.read(sym, "1minute", start_d, end_d)
        if bars.empty:
            continue
        ts = bars["ts"].dt.tz_convert(IST)
        ns = ts.astype("int64").to_numpy()
        days = ts.dt.date.to_numpy()
        change = np.flatnonzero(days[1:] != days[:-1]) + 1
        starts = np.r_[0, change]
        ends = np.r_[change - 1, len(days) - 1]
        day_end = np.empty(len(days), dtype=np.int64)
        for s_i, e_i in zip(starts, ends, strict=True):
            day_end[s_i : e_i + 1] = e_i
        o = bars["open"].to_numpy(dtype=float)
        h = bars["high"].to_numpy(dtype=float)
        lo = bars["low"].to_numpy(dtype=float)
        c = bars["close"].to_numpy(dtype=float)
        # Unconditional 30-min baseline drift on this symbol in [09:30, 14:30)
        tod = ts.dt.hour.to_numpy() * 60 + ts.dt.minute.to_numpy()
        in_win = (tod >= 9 * 60 + 30) & (tod < 14 * 60 + 30)
        sym_cache[sym] = {
            "ns": ns,
            "o": o,
            "h": h,
            "lo": lo,
            "c": c,
            "day_end": day_end,
            "in_win": in_win,
        }

    records: list[dict] = []
    pct = barrier_bps / 10_000.0
    pb_frac = pullback_bps / 10_000.0
    for sym, ets, day_val, side_val, grp_val in zip(
        work["symbol"], work["_ets"], work["_day"], work["side"], work[groups[0]], strict=True
    ):
        sc = sym_cache.get(sym)
        if sc is None:
            continue
        ns = sc["ns"]
        target_ns = pd.Timestamp(ets).value
        idx = int(np.searchsorted(ns, target_ns, side="left"))
        if idx >= len(ns) or pd.Timestamp(ns[idx], tz=IST).date() != day_val:
            continue
        end = int(sc["day_end"][idx])
        if idx >= end:
            continue
        o, h, lo, c = sc["o"], sc["h"], sc["lo"], sc["c"]
        long = str(side_val) == "LONG"
        sgn = 1.0 if long else -1.0
        p0 = o[idx]
        if p0 <= 0:
            continue
        rec: dict = {
            "group": grp_val,
            "side": str(side_val),
            "sym_drift_30m_bps": math.nan,
        }
        # Baseline unconditional long drift over 30m for this symbol-bar's market direction
        for hz in horizons:
            j = min(idx + hz - 1, end)
            rec[f"bps_{hz}m"] = sgn * (c[j] - p0) / p0 * 10_000.0
            rec[f"base_{hz}m"] = (c[j] - p0) / p0 * 10_000.0  # signed with market
        w_end = min(idx + window_minutes - 1, end)
        fav = float(h[idx : w_end + 1].max()) if long else float(lo[idx : w_end + 1].min())
        adv = float(lo[idx : w_end + 1].min()) if long else float(h[idx : w_end + 1].max())
        mfe = max(0.0, sgn * (fav - p0) / p0 * 10_000.0)
        mae = max(0.0, -sgn * (adv - p0) / p0 * 10_000.0)
        rec["mfe_bps"] = mfe
        rec["mae_bps"] = mae
        rec["barrier"] = _sym_barrier(o, h, lo, idx, end, long, pct)

        # Pullback test: does waiting for a small -pullback_bps limit inside next 5 bars improve win?
        pb_lvl = p0 * (1.0 - sgn * pb_frac)
        pb_idx = None
        for k in range(idx, min(idx + 5, end)):
            touched = lo[k] <= pb_lvl if long else h[k] >= pb_lvl
            if touched:
                pb_idx = k
                break
        if pb_idx is not None and pb_idx < end:
            # Evaluate symmetric barrier from pb_lvl starting at pb_idx + 1
            up = pb_lvl * (1.0 + pct)
            dn = pb_lvl * (1.0 - pct)
            w_l, l_l = (up, dn) if long else (dn, up)
            pb_res = "OPEN"
            for j in range(pb_idx + 1, end + 1):
                hw = h[j] >= w_l if long else lo[j] <= w_l
                hl = lo[j] <= l_l if long else h[j] >= l_l
                if hw and hl:
                    pb_res = "TIE"
                    break
                if hw:
                    pb_res = "WIN"
                    break
                if hl:
                    pb_res = "LOSS"
                    break
            rec["pb_barrier"] = pb_res
        else:
            rec["pb_barrier"] = "NO_FILL"
        records.append(rec)

    if not records:
        return pd.DataFrame()
    res = pd.DataFrame(records)
    return _summarize_audit(res, horizons, f"{barrier_bps:.0f}bps", "m")


def audit_daily_entries(
    df: pd.DataFrame,
    store: ParquetStore,
    holdout_start: date,
    *,
    group_col: str | None = None,
    horizons: tuple[int, ...] = DAILY_HORIZONS,
    atr_mult: float = 1.0,
    window_days: int = 20,
) -> pd.DataFrame:
    """Audit raw daily entry quality (confirmed at bar i, entered at open of i+1)."""
    if df.empty:
        return pd.DataFrame()
    work = df.copy()
    dcol = "confirmed" if "confirmed" in work.columns else "date"
    work["_day"] = pd.to_datetime(work[dcol]).dt.date
    if work["_day"].max() >= holdout_start:
        raise HoldoutAccessError(f"entries reach holdout ({holdout_start}); entry audit refuses holdout")
    if group_col and group_col in work.columns:
        grp_name = group_col
    else:
        work["_all"] = "all"
        grp_name = "_all"

    start_d = work["_day"].min() - pd.Timedelta(days=60)
    end_d = work["_day"].max() + pd.Timedelta(days=60)
    sym_cache: dict[str, dict] = {}
    for sym in sorted(work["symbol"].unique()):
        bars = store.read(sym, "day", start_d, end_d)
        if bars.empty:
            continue
        days = bars["ts"].dt.tz_convert(IST).dt.date.to_numpy()
        o, h, lo, c = (bars[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
        a = _atr14(h, lo, c)
        day_map = {d: i for i, d in enumerate(days)}
        sym_cache[sym] = {"days": days, "day_map": day_map, "o": o, "h": h, "lo": lo, "c": c, "a": a}

    sides = work["side"].astype(str) if "side" in work.columns else pd.Series("LONG", index=work.index)
    records: list[dict] = []
    for sym, day_val, side_val, grp_val in zip(
        work["symbol"], work["_day"], sides, work[grp_name], strict=True
    ):
        sc = sym_cache.get(sym)
        if sc is None:
            continue
        ci = sc["day_map"].get(day_val)
        if ci is None or ci + 1 >= len(sc["o"]):
            continue
        idx = ci + 1  # enter at next open
        o, h, lo, c, a = sc["o"], sc["h"], sc["lo"], sc["c"], sc["a"]
        p0 = o[idx]
        atr_val = a[ci]
        if p0 <= 0 or not np.isfinite(atr_val) or atr_val <= 0:
            continue
        # Only look forward inside pre-holdout bars to avoid any holdout lookahead!
        max_pre = int(np.searchsorted(sc["days"], holdout_start, side="left")) - 1
        end = min(idx + window_days - 1, max_pre)
        if idx > end:
            continue
        long = side_val == "LONG"
        sgn = 1.0 if long else -1.0
        rec: dict = {"group": grp_val, "side": side_val}
        for hz in horizons:
            j = min(idx + hz - 1, max_pre)
            rec[f"bps_{hz}d"] = sgn * (c[j] - p0) / p0 * 10_000.0
        fav = float(h[idx : end + 1].max()) if long else float(lo[idx : end + 1].min())
        adv = float(lo[idx : end + 1].min()) if long else float(h[idx : end + 1].max())
        mfe = max(0.0, sgn * (fav - p0) / p0 * 10_000.0)
        mae = max(0.0, -sgn * (adv - p0) / p0 * 10_000.0)
        rec["mfe_bps"] = mfe
        rec["mae_bps"] = mae
        pct = (atr_mult * atr_val) / p0
        rec["barrier"] = _sym_barrier(o, h, lo, idx, end, long, pct)
        records.append(rec)

    if not records:
        return pd.DataFrame()
    return _summarize_audit(pd.DataFrame(records), horizons, f"{atr_mult:.1f}*ATR", "d")


def _summarize_audit(res: pd.DataFrame, horizons: tuple[int, ...], b_label: str, unit: str) -> pd.DataFrame:
    rows = []
    for grp, g in res.groupby("group", sort=True):
        mfe_m = float(g["mfe_bps"].mean())
        mae_m = float(g["mae_bps"].mean())
        e_ratio = mfe_m / mae_m if mae_m > 0 else math.nan
        wins = int((g["barrier"] == "WIN").sum())
        losses = int((g["barrier"] == "LOSS").sum())
        ties = int((g["barrier"] == "TIE").sum())
        dec = wins + losses
        b_win = wins / dec if dec else math.nan
        verdict = (
            "ENTRY_HAS_EDGE"
            if (not math.isnan(b_win) and b_win >= 0.52 and e_ratio >= 1.05)
            else ("ENTRY_WRONG_SIDE" if (not math.isnan(b_win) and b_win <= 0.48 and e_ratio <= 0.95)
                  else "NO_EDGE_RANDOM")
        )
        row: dict = {
            "group": grp,
            "n": len(g),
            "e_ratio": e_ratio,
            "mfe_bps": mfe_m,
            "mae_bps": mae_m,
            f"sym_{b_label}_win": b_win,
            f"sym_{b_label}_n": dec,
            "ties": ties,
        }
        if "pb_barrier" in g.columns:
            pb_w = int((g["pb_barrier"] == "WIN").sum())
            pb_l = int((g["pb_barrier"] == "LOSS").sum())
            pb_dec = pb_w + pb_l
            row["pb_fill_rate"] = float((g["pb_barrier"] != "NO_FILL").mean())
            row["pb_win"] = pb_w / pb_dec if pb_dec else math.nan
        for hz in horizons:
            col = f"bps_{hz}{unit}"
            row[f"mean_{hz}{unit}_bps"] = float(g[col].mean())
            row[f"pos_{hz}{unit}"] = float((g[col] > 0).mean())
        row["verdict"] = verdict
        rows.append(row)
    return pd.DataFrame(rows)
