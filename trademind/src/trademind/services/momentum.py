"""T33: a momentum portfolio on the point-in-time index (D52), after NSE's Nifty200 Momentum 30.

Twice a year, at the last close of June and December, every member with 252 sessions of history is
scored by the mean of the z-scores of its 6- and 12-month returns divided by its 1-year volatility;
the top `TOP` are held in equal weight until the next rebalance. The benchmark holds every member
in equal weight on the same schedule with the same costs. Only closes up to a rebalance day are
used to choose it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

TOP = 30
SHORT, LONG = 126, 252


def scores(closes: pd.DataFrame, i: int, members: list[str]) -> pd.Series:
    """Momentum score per member at row i of a wide close table (rows: sessions)."""
    rows = {}
    for s in members:
        if s not in closes:
            continue
        c = closes[s].iloc[: i + 1]
        if c.iloc[-LONG - 1 :].isna().any() or len(c) <= LONG:
            continue
        r6, r12 = c.iloc[-1] / c.iloc[-SHORT - 1] - 1, c.iloc[-1] / c.iloc[-LONG - 1] - 1
        vol = np.log(c.iloc[-LONG - 1 :]).diff().dropna().std() * np.sqrt(252)
        if vol > 0:
            rows[s] = (r6 / vol, r12 / vol)
    if not rows:
        return pd.Series(dtype=float)
    m = pd.DataFrame(rows, index=["m6", "m12"]).T
    z = (m - m.mean()) / m.std(ddof=0)
    return z.mean(axis=1).sort_values(ascending=False)


def rebalance_rows(dates: list[date], start: date, end: date) -> list[int]:
    """Row index of the last session of each June and December in [start, end]."""
    out = []
    for k, d in enumerate(dates):
        if not (start <= d <= end) or d.month not in (6, 12):
            continue
        nxt = dates[k + 1] if k + 1 < len(dates) else None
        if nxt is None or nxt.month != d.month:
            out.append(k)
    return out


@dataclass
class Run:
    periods: list[dict] = field(default_factory=list)
    equity: pd.Series = field(default_factory=pd.Series)


def backtest(
    closes: pd.DataFrame,
    members_on: Callable[[date], list[str]],
    rebal: list[int],
    end_row: int,
    pick: Callable[[pd.DataFrame, int, list[str]], list[str]],
    cost_rate: float,
) -> Run:
    """Hold `pick`'s choice from each rebalance row to the next (the last period to `end_row`).
    `cost_rate` is charged on the value traded at each rebalance (both sides together)."""
    dates = list(closes.index)
    run = Run()
    value = 1.0
    held: dict[str, float] = {}  # symbol -> value held after the last rebalance, drifted
    curve = {}
    ends = rebal[1:] + [end_row]
    for a, b in zip(rebal, ends, strict=True):
        chosen = pick(closes, a, members_on(dates[a]))
        if not chosen:
            continue
        target = {s: value / len(chosen) for s in chosen}
        traded = sum(abs(target.get(s, 0.0) - held.get(s, 0.0)) for s in set(target) | set(held))
        cost = traded * cost_rate
        value -= cost
        weights = {s: value / len(chosen) for s in chosen}
        seg = closes.iloc[a : b + 1][list(weights)].ffill()
        rel = seg / seg.iloc[0]
        path = (rel * pd.Series(weights)).sum(axis=1)
        for d, v in path.items():
            curve[d] = v
        start_value = value
        value = float(path.iloc[-1])
        held = {s: float(weights[s] * rel[s].iloc[-1]) for s in weights}
        run.periods.append(
            {
                "start": dates[a],
                "end": dates[b],
                "n": len(chosen),
                "turnover": traded / start_value,
                "cost": cost / (start_value + cost),
                "return": value / (start_value + cost) - 1,
                "holdings": ",".join(sorted(chosen)),
            }
        )
    run.equity = pd.Series(curve).sort_index()
    return run


def top_n(n: int = TOP) -> Callable[[pd.DataFrame, int, list[str]], list[str]]:
    return lambda closes, i, members: list(scores(closes, i, members).index[:n])


def all_members(closes: pd.DataFrame, i: int, members: list[str]) -> list[str]:
    row = closes.iloc[i]
    return [s for s in members if s in closes and pd.notna(row[s])]


def max_drawdown(equity: pd.Series) -> float:
    return float((equity / equity.cummax() - 1).min()) if len(equity) else float("nan")


def cagr(equity: pd.Series) -> float:
    if len(equity) < 2:
        return float("nan")
    years = (pd.Timestamp(equity.index[-1]) - pd.Timestamp(equity.index[0])).days / 365.25
    return float((equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1)
