"""T26 step 2: pattern words from the last swings, and what happened after each one.

A **letter** describes one swing leg, the move between two pivots: where it ended (HH, LH, HL,
LL) and its size in ATR14 at its end (1 small: under 4 ATR, 2 medium: 4 to 7, 3 large: over 7).
A **word** is the last `length` letters at the moment the latest pivot is confirmed, for example
`LL3 LH2 HL1 HH2`. Nobody names the shapes; they come from the data.

**What happened next** is measured with one fixed rule (D40), set before any result was seen:
- the side follows the move that confirmed the last pivot: a confirmed low means price is rising,
  so long; a confirmed high, short (shorts are counted for information: delivery can't be shorted);
- entry at the next session's open, with slippage; skipped if that open is already beyond the stop;
- stop just beyond the last pivot, target 2R from the entry, close after 20 sessions;
- within a day the stop is assumed to come first; a gap through stop or target fills at the open;
- 1R = Rs 1,000, notional cap and delivery costs as for swing (PLAN 6, 7).

Only stocks that were index members on the confirmation day count. Data ends where the research
period ends, so a trade still open then closes at the last close (`PERIOD_END`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from trademind.services.paper_broker.costs import compute_costs, slippage_fraction
from trademind.services.patterns.levels import touches_at
from trademind.services.patterns.swings import ATR_MULT, Pivot, atr, find_swings
from trademind.shared.config import AppConfig
from trademind.shared.enums import Segment

LENGTH = 4
SIZE_CUTS = (4.0, 7.0)  # in ATR14: under 4 small (1), 4 to 7 medium (2), over 7 large (3)
TARGET_R = 2.0
MAX_HOLD = 20


@dataclass(frozen=True)
class Rule:
    target_r: float = TARGET_R
    max_hold: int = MAX_HOLD
    risk_inr: float = 1000.0
    max_notional_inr: float = 500_000.0


def size_class(move: float, a: float) -> int:
    x = move / a
    return 1 if x < SIZE_CUTS[0] else 2 if x <= SIZE_CUTS[1] else 3


def letters(pivots: list[Pivot], a: np.ndarray) -> list[str | None]:
    """Letter of the leg ending at each pivot; None for the first pivot, an unlabelled pivot or
    missing ATR."""
    out: list[str | None] = [None]
    for prev, p in zip(pivots, pivots[1:], strict=False):
        ok = p.label and np.isfinite(a[p.i]) and a[p.i] > 0
        out.append(f"{p.label}{size_class(abs(p.price - prev.price), a[p.i])}" if ok else None)
    return out


def excursions(
    h: np.ndarray,
    lo: np.ndarray,
    start: int,
    k: int,
    long: bool,
    entry: float,
    rpu: float,
    reason: str,
    stop: float,
    target: float,
) -> tuple[float, float]:
    """(MFE, MAE) in R from entry over bars start..k. On the exit bar of a stop the favourable
    extreme is left out, and on the exit bar of a target the adverse one: the order of a bar's high
    and low is unknown, matching the stop-first rule."""
    fav = h if long else lo
    adv = lo if long else h
    sgn = 1.0 if long else -1.0
    f_end = k if reason == "STOP" else k + 1
    a_end = k if reason == "TARGET" else k + 1
    best = fav[start:f_end]
    worst = adv[start:a_end]
    mfe = max(0.0, sgn * ((best.max() if long else best.min()) - entry) / rpu) if len(best) else 0.0
    mae = max(0.0, -sgn * ((worst.min() if long else worst.max()) - entry) / rpu) if len(worst) else 0.0
    if reason == "STOP":
        mae = max(mae, sgn * (entry - stop) / rpu)
    if reason == "TARGET":
        mfe = max(mfe, sgn * (target - entry) / rpu)
    return mfe, mae


def simulate(
    o: np.ndarray,
    h: np.ndarray,
    lo: np.ndarray,
    c: np.ndarray,
    start: int,
    long: bool,
    stop: float,
    rule: Rule,
    slip: float,
    cfg: AppConfig,
) -> dict | None:
    """One trade entered at the open of bar `start`. None when the open is already beyond the stop
    or the trade can't be sized."""
    if start >= len(o):
        return None
    sgn = 1.0 if long else -1.0
    entry = o[start] * (1 + sgn * slip)
    rpu = sgn * (entry - stop)
    if rpu <= 0 or sgn * (o[start] - stop) <= 0:
        return None
    target = entry + sgn * rule.target_r * rpu
    qty = min(math.floor(rule.risk_inr / rpu), math.floor(rule.max_notional_inr / entry))
    if qty < 1:
        return None
    raw, reason, k = c[-1], "PERIOD_END", len(o) - 1
    for k in range(start, min(len(o), start + rule.max_hold)):
        first = k > start
        if long:
            if first and o[k] <= stop:
                raw, reason = o[k], "STOP"
            elif lo[k] <= stop:
                raw, reason = stop, "STOP"
            elif first and o[k] >= target:
                raw, reason = o[k], "TARGET"
            elif h[k] >= target:
                raw, reason = target, "TARGET"
        else:
            if first and o[k] >= stop:
                raw, reason = o[k], "STOP"
            elif h[k] >= stop:
                raw, reason = stop, "STOP"
            elif first and o[k] <= target:
                raw, reason = o[k], "TARGET"
            elif lo[k] <= target:
                raw, reason = target, "TARGET"
        if reason in ("STOP", "TARGET"):
            break
        if k == start + rule.max_hold - 1:
            raw, reason = c[k], "TIME"
            break
    mfe, mae = excursions(h, lo, start, k, long, entry, rpu, reason, stop, target)
    exit_price = raw * (1 - sgn * slip)
    gross = sgn * (exit_price - entry) * qty
    buy, sell = (entry, exit_price) if long else (exit_price, entry)
    cost = compute_costs(Segment.EQ_DELIVERY, buy * qty, sell * qty, cfg.costs).total
    risk = rpu * qty
    return {
        "entry": entry,
        "stop": stop,
        "target": target,
        "exit": exit_price,
        "exit_reason": reason,
        "days_held": k - start + 1,
        "mfe_r": mfe,
        "mae_r": mae,
        "gross_r": gross / risk,
        "cost_r": cost / risk,
        "net_r": (gross - cost) / risk,
        "risk_pct": rpu / entry * 100,
    }


def symbol_events(
    daily: pd.DataFrame,
    symbol: str,
    cfg: AppConfig,
    length: int = LENGTH,
    atr_mult: float = ATR_MULT,
    rule: Rule | None = None,
) -> list[dict]:
    """Every word occurrence of one stock with its measured trade. `daily` must already end at the
    last research day."""
    rule = rule or Rule()
    d = daily.reset_index(drop=True)
    o, h, lo, c = (d[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    a = atr(h, lo, c)
    piv = find_swings(h, lo, c, atr_mult)
    let = letters(piv, a)
    days = d["ts"].dt.tz_convert("Asia/Kolkata").dt.date.to_numpy()
    slip = slippage_fraction(Segment.EQ_DELIVERY, cfg.costs)
    out = []
    for k in range(length, len(piv)):
        word = let[k - length + 1 : k + 1]
        if any(x is None for x in word):
            continue
        p = piv[k]
        long = p.kind == "L"
        t = simulate(o, h, lo, c, p.confirmed + 1, long, p.price, rule, slip, cfg)
        if t is None:
            continue
        out.append(
            {
                "symbol": symbol,
                "confirmed": days[p.confirmed],
                "pivot_date": days[p.i],
                "word": " ".join(word),
                "side": "LONG" if long else "SHORT",
                # earlier turns within TOL_ATR of this pivot, visible at confirmation (step 5, D42)
                "level_touches": touches_at(p, piv, a, p.confirmed),
                **t,
            }
        )
    return out


def word_summary(ev: pd.DataFrame, min_count: int = 0) -> pd.DataFrame:
    """Per word and side: occurrences, stocks, years, win rate, mean gross, cost and net R, the
    share of years (with 10+ occurrences) whose mean net R is above zero, and net R before and
    from 2016 (the early years have the survivorship gap)."""
    if ev.empty:
        return pd.DataFrame()
    e = ev.assign(year=pd.to_datetime(ev["confirmed"]).dt.year, win=ev["net_r"] > 0)
    rows = []
    for (word, side), g in e.groupby(["word", "side"], sort=False):
        if len(g) < min_count:
            continue
        by_year = g.groupby("year")["net_r"].agg(["count", "mean"])
        counted = by_year[by_year["count"] >= 10]
        rows.append(
            {
                "word": word,
                "side": side,
                "n": len(g),
                "stocks": g["symbol"].nunique(),
                "years": g["year"].nunique(),
                "win_rate": g["win"].mean(),
                "gross_r": g["gross_r"].mean(),
                "cost_r": g["cost_r"].mean(),
                "net_r": g["net_r"].mean(),
                "positive_years": f"{int((counted['mean'] > 0).sum())}/{len(counted)}",
                "net_r_to_2015": g.loc[g["year"] < 2016, "net_r"].mean(),
                "net_r_from_2016": g.loc[g["year"] >= 2016, "net_r"].mean(),
            }
        )
    return pd.DataFrame(rows).sort_values(["n"], ascending=False).reset_index(drop=True)


def word_svg(word: str, side: str, w: int = 150, h: int = 64) -> str:
    """A schematic of the word: each leg up or down by its size class, the last point marked."""
    pts = [0.0]
    for tok in word.split():
        up = tok[:2] in ("HH", "LH")
        pts.append(pts[-1] + (1 if up else -1) * int(tok[2]))
    lo_, hi_ = min(pts), max(pts)
    span = (hi_ - lo_) or 1
    xs = [8 + k * (w - 16) / (len(pts) - 1) for k in range(len(pts))]
    ys = [6 + (hi_ - p) / span * (h - 12) for p in pts]
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys, strict=True))
    arrow = "up" if side == "LONG" else "dn"
    return (
        f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="{word}">'
        f'<polyline points="{poly}" class="zz"/><circle cx="{xs[-1]:.1f}" cy="{ys[-1]:.1f}" r="3.5" '
        f'class="{arrow}"/></svg>'
    )
