"""D50: forward paper for the trap-avoiding entry rule on daily swing turns.

Stateless and reproducible: each evening every signal since the start date is recomputed from the
stored day candles, so the same data always gives the same trades. A turn confirmed on the last
stored day is a **pending** entry for the next open; a trade whose data has not yet reached its
target, stop or 20th session is **open**, marked at the last close.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from trademind.services.paper_broker.costs import slippage_fraction
from trademind.services.patterns.swings import ATR_MULT, atr, find_swings
from trademind.services.patterns.words import LENGTH, Rule, letters, simulate
from trademind.shared.clock import IST
from trademind.shared.config import AppConfig
from trademind.shared.enums import Segment

MIN_CLOSE_LOC = 2 / 3  # confirmation day closes in the top third of its range
MIN_STOP_PCT = 2.0  # the stop must be more than this far below the entry open


def close_loc(h: float, lo: float, c: float) -> float:
    return (c - lo) / (h - lo) if h > lo else 0.5


def scan(
    daily: pd.DataFrame, symbol: str, cfg: AppConfig, since: date, rule: Rule | None = None
) -> list[dict]:
    """Every long turn confirmed on or after `since`, with its status: pending, skipped (and why),
    open or closed."""
    rule = rule or Rule()
    d = daily.reset_index(drop=True)
    o, h, lo, c = (d[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    days = d["ts"].dt.tz_convert(IST).dt.date.to_numpy()
    a = atr(h, lo, c)
    piv = find_swings(h, lo, c, ATR_MULT)
    let = letters(piv, a)
    slip = slippage_fraction(Segment.EQ_DELIVERY, cfg.costs)
    out = []
    for k in range(LENGTH, len(piv)):
        p = piv[k]
        word = let[k - LENGTH + 1 : k + 1]
        if p.kind != "L" or any(x is None for x in word) or days[p.confirmed] < since:
            continue
        i, s = p.confirmed, p.confirmed + 1
        row = {
            "symbol": symbol,
            "confirmed": days[i],
            "word": " ".join(word),
            "stop": p.price,
            "close_loc": close_loc(h[i], lo[i], c[i]),
        }
        if row["close_loc"] < MIN_CLOSE_LOC:
            out.append({**row, "status": "skipped", "why": "weak close"})
            continue
        if s >= len(o):
            out.append({**row, "status": "pending", "why": ""})
            continue
        stop_pct = (o[s] - p.price) / o[s] * 100
        if stop_pct <= MIN_STOP_PCT:
            out.append(
                {**row, "status": "skipped", "why": f"stop {stop_pct:.1f}% away", "stop_pct": stop_pct}
            )
            continue
        t = simulate(o, h, lo, c, s, True, p.price, rule, slip, cfg)
        if t is None:
            out.append({**row, "status": "skipped", "why": "opened below the stop"})
            continue
        status = "open" if t["exit_reason"] == "PERIOD_END" else "closed"
        out.append(
            {
                **row,
                **t,
                "status": status,
                "why": "",
                "entry_date": days[s],
                "stop_pct": stop_pct,
                "exit_date": days[min(s + t["days_held"] - 1, len(days) - 1)],
            }
        )
    return out


def summary(df: pd.DataFrame) -> dict:
    closed = df[df["status"] == "closed"] if len(df) else df
    r = closed["net_r"].to_numpy(dtype=float) if len(closed) else np.array([])
    return {
        "closed": len(r),
        "win_rate": float((r > 0).mean()) if len(r) else float("nan"),
        "mean_r": float(r.mean()) if len(r) else float("nan"),
        "sum_r": float(r.sum()),
    }
