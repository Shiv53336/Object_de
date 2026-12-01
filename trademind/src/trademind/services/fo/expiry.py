"""Expiry-day straddle tests (D49) on daily index option prices.

A **straddle** is a call and a put at the same strike and expiry, both bought (long) or both sold
(short). Every trade is one straddle on an index's own expiry day, measured per unit of the index
and as a share of the premium at entry, after costs and slippage.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from trademind.services.paper_broker.costs import compute_costs, slippage_fraction
from trademind.shared.config import CostsConfig
from trademind.shared.enums import Segment

TESTS = ("long_open_close", "short_open_close", "short_prev_close")
REF_LOT = {"NIFTY": 50, "BANKNIFTY": 25}
SEBI_CHANGE = date(2024, 11, 20)


@dataclass(frozen=True)
class Leg:
    entry: float
    exit: float


def leg_costs(buy: float, sell: float, lot: int, costs: CostsConfig) -> float:
    """Costs of one round trip of one option leg, per unit, in index points."""
    return compute_costs(Segment.OPT, buy * lot, sell * lot, costs).total / lot


def straddle_result(ce: Leg, pe: Leg, long: bool, lot: int, costs: CostsConfig) -> dict:
    """Gross, costs and net per unit for one straddle, with slippage on every fill."""
    s = slippage_fraction(Segment.OPT, costs)
    gross = cost = 0.0
    premium = ce.entry + pe.entry
    for leg in (ce, pe):
        if long:
            buy, sell = leg.entry * (1 + s), leg.exit * (1 - s)
        else:
            sell, buy = leg.entry * (1 - s), leg.exit * (1 + s)
        gross += sell - buy
        cost += leg_costs(buy, sell, lot, costs)
    net = gross - cost
    return {
        "premium": premium,
        "gross_pts": gross,
        "cost_pts": cost,
        "net_pts": net,
        "net_pct": net / premium if premium > 0 else math.nan,
    }


def expiry_trades(
    opts: pd.DataFrame, index_day: pd.DataFrame, symbol: str, test: str, costs: CostsConfig
) -> pd.DataFrame:
    """One straddle per expiry day of `symbol`. `opts`: the index option table; `index_day`: the
    index's day candles indexed by session date with open and close."""
    o = opts[opts["symbol"] == symbol].copy()
    o["date"] = pd.to_datetime(o["date"]).dt.date
    o["expiry"] = pd.to_datetime(o["expiry"]).dt.date
    sessions = list(index_day.index)
    prev = {d: sessions[k - 1] for k, d in enumerate(sessions) if k > 0}
    lot = REF_LOT[symbol]
    rows = []
    for d in sorted(set(o.loc[o["expiry"] == o["date"], "date"])):
        if d not in index_day.index:
            continue
        if test == "short_prev_close":
            p = prev.get(d)
            if p is None or p not in index_day.index:
                continue
            entry_day, ref = o[(o["date"] == p) & (o["expiry"] == d)], float(index_day.at[p, "close"])
            exit_day = o[(o["date"] == d) & (o["expiry"] == d)]
            entry_col, exit_col = "close", "close"
        else:
            entry_day = exit_day = o[(o["date"] == d) & (o["expiry"] == d)]
            ref = float(index_day.at[d, "open"])
            entry_col, exit_col = "open", "close"
        strikes = np.array(sorted(set(entry_day["strike"])))
        if not len(strikes):
            continue
        k = float(strikes[np.argmin(np.abs(strikes - ref))])
        legs = {}
        for typ in ("CE", "PE"):
            a = entry_day[(entry_day["strike"] == k) & (entry_day["opt"] == typ)]
            b = exit_day[(exit_day["strike"] == k) & (exit_day["opt"] == typ)]
            if a.empty or b.empty:
                break
            e, x = float(a[entry_col].iloc[0]), float(b[exit_col].iloc[0])
            if e <= 0 or x <= 0:
                break
            legs[typ] = Leg(e, x)
        if len(legs) != 2:
            continue
        r = straddle_result(legs["CE"], legs["PE"], test.startswith("long"), lot, costs)
        rows.append(
            {
                "date": d,
                "symbol": symbol,
                "test": test,
                "strike": k,
                "ref": ref,
                "ce_entry": legs["CE"].entry,
                "pe_entry": legs["PE"].entry,
                "ce_exit": legs["CE"].exit,
                "pe_exit": legs["PE"].exit,
                **r,
            }
        )
    return pd.DataFrame(rows)
