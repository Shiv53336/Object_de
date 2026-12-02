"""Why a set of trades won or lost, and what to test next (T32, the learning loop).

`diagnose` turns any trade table into plain facts: edge before and after costs, traps, give-backs,
how far trades ran, year-by-year stability, recent decay and the market regime. `propose` applies
fixed, readable rules to those facts and names the next test to try. Nothing here changes a
strategy: proposals go to the owner, and each one that runs is a new ledger hypothesis.

Columns used when present: net_r (required), gross_r, cost_r, mfe_r, exit_reason, a date column
(`confirmed` or `date`) and market_up (the Nifty above its 200-day average on the signal day).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

TRAP_MFE = 0.5  # stopped without ever reaching +0.5R
GIVEBACK_MFE = 1.0  # reached +1R, then stopped
MIN_SPLIT = 100  # trades needed on each side of a split before reading anything into it
RECENT_YEARS = 3

# Thresholds of the proposal rules, fixed with the rules (T32).
TRAP_HIGH = 0.25
GIVEBACK_HIGH = 0.10
REGIME_GAP = 0.10
DECAY_GAP = 0.10
STABLE_SHARE = 0.5


@dataclass
class Diagnosis:
    name: str
    n: int
    win_rate: float
    net_r: float
    gross_r: float | None = None
    cost_r: float | None = None
    trap: float | None = None
    giveback: float | None = None
    reach_1r: float | None = None
    reach_2r: float | None = None
    time_exit: float | None = None
    positive_years: tuple[int, int] = (0, 0)
    recent_r: float | None = None
    earlier_r: float | None = None
    up_r: float | None = None
    down_r: float | None = None
    stock_up_r: float | None = None
    stock_down_r: float | None = None
    by_year: dict[int, float] = field(default_factory=dict)


def from_journal_trades(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize Journal.read_trades output into the columns `diagnose` expects."""
    if df.empty:
        return pd.DataFrame(columns=["net_r"])
    out = pd.DataFrame(index=df.index)
    out["net_r"] = df["r_multiple"].astype(float)
    if "risk_per_unit" in df and "qty" in df:
        risk = df["risk_per_unit"].astype(float) * df["qty"].astype(float)
        valid = risk > 0
        if "gross_pnl" in df:
            out["gross_r"] = np.where(valid, df["gross_pnl"].astype(float) / risk, np.nan)
        if "costs" in df:
            out["cost_r"] = np.where(valid, df["costs"].astype(float) / risk, np.nan)
    for col in ("mfe_r", "mae_r", "exit_reason"):
        if col in df:
            out[col] = df[col]
    if "entry_ts" in df:
        out["date"] = pd.to_datetime(df["entry_ts"], utc=True).dt.tz_convert("Asia/Kolkata").dt.date
    if "context" in df:
        out["market_up"] = df["context"].map(
            lambda c: True
            if isinstance(c, dict) and c.get("market_regime") == "TRENDING_UP"
            else (False if isinstance(c, dict) and c.get("market_regime") == "TRENDING_DOWN" else np.nan)
        )
    return out


def _mean(s: pd.Series) -> float | None:
    return float(s.mean()) if len(s) else None


def diagnose(df: pd.DataFrame, name: str, min_year: int = 10) -> Diagnosis:
    r = df["net_r"].astype(float)
    d = Diagnosis(
        name,
        len(df),
        float((r > 0).mean()) if len(df) else math.nan,
        float(r.mean()) if len(df) else math.nan,
    )
    if not len(df):
        return d
    if "gross_r" in df:
        d.gross_r = float(df["gross_r"].mean())
    if "cost_r" in df:
        d.cost_r = float(df["cost_r"].mean())
    if "mfe_r" in df and df["mfe_r"].notna().any():
        m = df["mfe_r"].astype(float)
        stop = (
            df["exit_reason"].astype(str).eq("STOP")
            if "exit_reason" in df
            else pd.Series(False, index=df.index)
        )
        d.trap = float((stop & (m < TRAP_MFE)).mean())
        d.giveback = float((stop & (m >= GIVEBACK_MFE)).mean())
        d.reach_1r = float((m >= 1).mean())
        d.reach_2r = float((m >= 2).mean())
    if "exit_reason" in df:
        d.time_exit = float(df["exit_reason"].astype(str).isin(["TIME", "SQUAREOFF"]).mean())
    col = "confirmed" if "confirmed" in df else "date" if "date" in df else None
    if col is not None:
        y = pd.to_datetime(df[col]).dt.year
        g = r.groupby(y).agg(["count", "mean"])
        counted = g[g["count"] >= min_year]
        d.by_year = {int(k): float(v) for k, v in counted["mean"].items()}
        d.positive_years = (int((counted["mean"] > 0).sum()), len(counted))
        last = int(y.max())
        recent = y > last - RECENT_YEARS
        if recent.sum() >= MIN_SPLIT and (~recent).sum() >= MIN_SPLIT:
            d.recent_r, d.earlier_r = _mean(r[recent]), _mean(r[~recent])
    if "market_up" in df:
        mu = df["market_up"].dropna()
        if len(mu) == len(df):
            up = df["market_up"].astype(bool)
            if up.sum() >= MIN_SPLIT and (~up).sum() >= MIN_SPLIT:
                d.up_r, d.down_r = _mean(r[up]), _mean(r[~up])
        elif len(mu) >= 2 * MIN_SPLIT:
            sub = df.loc[mu.index]
            up = mu.astype(bool)
            if up.sum() >= MIN_SPLIT and (~up).sum() >= MIN_SPLIT:
                d.up_r, d.down_r = _mean(r.loc[sub.index][up]), _mean(r.loc[sub.index][~up])
    if "stock_up" in df:
        su = df["stock_up"].dropna()
        if len(su) >= 2 * MIN_SPLIT:
            up = su.astype(bool)
            if up.sum() >= MIN_SPLIT and (~up).sum() >= MIN_SPLIT:
                d.stock_up_r, d.stock_down_r = _mean(r.loc[su.index][up]), _mean(r.loc[su.index][~up])
    return d


@dataclass(frozen=True)
class Proposal:
    problem: str
    evidence: str
    next_test: str


def propose(d: Diagnosis) -> list[Proposal]:
    """Readable rules, checked in order; the first ones are the most basic problems."""
    out: list[Proposal] = []
    if d.gross_r is not None and d.cost_r is not None:
        if d.gross_r <= 0:
            out.append(
                Proposal(
                    "no edge before costs",
                    f"mean gross {d.gross_r:+.3f}R",
                    "change the signal itself; filters cannot help a signal that loses before costs",
                )
            )
        elif d.gross_r <= d.cost_r:
            out.append(
                Proposal(
                    "costs eat the edge",
                    f"gross {d.gross_r:+.3f}R against costs {d.cost_r:.3f}R",
                    "a longer holding period or timeframe, where the same costs are a smaller share",
                )
            )
    if d.trap is not None and d.trap >= TRAP_HIGH:
        out.append(
            Proposal(
                "entries walk into traps",
                f"{d.trap:.0%} stopped without ever reaching +{TRAP_MFE}R",
                "an entry confirmation: strong close, a retest of the level, or a stop beyond the "
                "crowded level",
            )
        )
    if d.giveback is not None and d.giveback >= GIVEBACK_HIGH:
        out.append(
            Proposal(
                "winners given back",
                f"{d.giveback:.0%} reached +{GIVEBACK_MFE}R and then hit the stop",
                "an exit change: stop to break-even at +1R, or trail under swing lows",
            )
        )
    if d.reach_2r is not None and d.time_exit is not None and d.reach_2r < 0.25 and d.time_exit >= 0.35:
        out.append(
            Proposal(
                "moves too small for the target",
                f"only {d.reach_2r:.0%} ever reached +2R; {d.time_exit:.0%} ended on time",
                "a nearer target, or a longer holding period",
            )
        )
    if d.up_r is not None and d.down_r is not None and abs(d.up_r - d.down_r) >= REGIME_GAP:
        better = "rising" if d.up_r > d.down_r else "falling"
        out.append(
            Proposal(
                "depends on the market regime",
                f"{d.up_r:+.3f}R with the Nifty above its 200-day average, {d.down_r:+.3f}R below",
                f"a market filter: trade only in a {better} market",
            )
        )
    if (
        d.stock_up_r is not None
        and d.stock_down_r is not None
        and abs(d.stock_up_r - d.stock_down_r) >= REGIME_GAP
    ):
        better = "uptrending" if d.stock_up_r > d.stock_down_r else "downtrending"
        out.append(
            Proposal(
                "depends on the stock trend",
                f"{d.stock_up_r:+.3f}R above SMA200, {d.stock_down_r:+.3f}R below",
                f"a stock trend filter: trade only {better} stocks",
            )
        )
    if d.recent_r is not None and d.earlier_r is not None and d.earlier_r - d.recent_r >= DECAY_GAP:
        out.append(
            Proposal(
                "the edge is fading",
                f"last {RECENT_YEARS} years {d.recent_r:+.3f}R, before {d.earlier_r:+.3f}R",
                "find what changed (costs, regime, crowding) before trusting older years",
            )
        )
    pos, tot = d.positive_years
    if tot and pos / tot < STABLE_SHARE:
        out.append(
            Proposal(
                "unstable from year to year",
                f"positive in {pos} of {tot} years",
                "do not trade it; any average comes from a few good years",
            )
        )
    return out


def fmt(x: float | None, kind: str = "r") -> str:
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "-"
    return f"{x:+.3f}" if kind == "r" else f"{x:.0%}"
