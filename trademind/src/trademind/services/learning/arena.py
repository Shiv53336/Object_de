"""T34 closed loop: the learning loop's proposals become frozen paper variants that run side by side
on new days, are scored against a control, and are retired or put up for owner review (D53).

A **variant** is a fixed rule over daily long swing turns (D40): an entry filter, a market filter,
a target and a holding limit. Variants are generated from the diagnosis by fixed rules, frozen with
their creation date, and counted only on turns confirmed from that date. Nothing here trades: the
best a variant can reach is "owner review".
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from trademind.services.learning.diagnose import Diagnosis, propose
from trademind.services.learning.validation import day_block_lower_bound
from trademind.services.paper_broker.costs import slippage_fraction
from trademind.services.patterns.swings import ATR_MULT, atr, find_swings
from trademind.services.patterns.words import LENGTH, Rule, letters, simulate
from trademind.shared.clock import IST
from trademind.shared.config import AppConfig
from trademind.shared.enums import Segment

JUDGE_AT = 100  # closed trades before a variant is judged
MAX_PER_ROUND = 6  # new variants the loop may add in one round (the test budget)
STRONG_CLOSE, WIDE_STOP = 2 / 3, 2.0
NEAR_TARGET, LONG_HOLD = 1.5, 40


@dataclass(frozen=True)
class Variant:
    name: str
    min_close_loc: float = 0.0  # confirmation-day close location in its range
    min_stop_pct: float = 0.0  # stop more than this % below the entry open
    market: str = "any"  # any | up | down: the Nifty vs its 200-day average on the confirmation day
    target_r: float = 2.0
    max_hold: int = 20
    origin: str = ""
    created: str = ""

    def key(self) -> str:
        return (
            f"{self.min_close_loc:.3f}|{self.min_stop_pct:.1f}|{self.market}|{self.target_r:.2f}|"
            f"{self.max_hold}"
        )


def generate(d: Diagnosis, today: date) -> list[Variant]:
    """Fixed rules from the baseline's diagnosis to variants: the control, then one variant per
    problem found, then the entry fix combined with the market fix."""
    problems = {p.problem for p in propose(d)}
    out = [Variant("control", origin="every long swing turn (D40)")]
    entry = Variant("entry", STRONG_CLOSE, WIDE_STOP, origin="entries walk into traps")
    better = "down" if (d.down_r or 0) > (d.up_r or 0) else "up"
    if "entries walk into traps" in problems:
        out.append(entry)
    if "depends on the market regime" in problems:
        out.append(Variant(f"market_{better}", market=better, origin="depends on the market regime"))
        if "entries walk into traps" in problems:
            out.append(
                replace(
                    entry, name=f"entry+market_{better}", market=better, origin="traps and the market regime"
                )
            )
    if "moves too small for the target" in problems:
        out.append(
            replace(entry, name="entry+target1.5", target_r=NEAR_TARGET, origin="moves too small for 2R")
        )
        out.append(replace(entry, name="entry+hold40", max_hold=LONG_HOLD, origin="moves too small for 2R"))
    if "costs eat the edge" in problems:
        out.append(Variant("hold40", max_hold=LONG_HOLD, origin="costs eat the edge"))
    seen, uniq = set(), []
    for v in out:
        if v.key() not in seen:
            seen.add(v.key())
            uniq.append(replace(v, created=today.isoformat()))
    return uniq[: MAX_PER_ROUND + 1]  # the control does not count against the budget


def load_variants(path: Path) -> list[Variant]:
    if not path.exists():
        return []
    return [Variant(**v) for v in json.loads(path.read_text(encoding="utf-8"))]


def save_variants(path: Path, variants: list[Variant]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([asdict(v) for v in variants], indent=2), encoding="utf-8", newline="\n")


def merge(existing: list[Variant], new: list[Variant]) -> list[Variant]:
    """Existing variants stay frozen (with their creation date); new rules are added."""
    keys = {v.key() for v in existing}
    return existing + [v for v in new if v.key() not in keys]


def scan(
    daily: pd.DataFrame,
    symbol: str,
    cfg: AppConfig,
    since: date,
    variants: list[Variant],
    market_up: Callable[[date], bool | None],
) -> list[dict]:
    """Every long turn confirmed on or after `since`, under every variant: pending, skipped, open or
    closed. The swings are computed once; each variant only filters and simulates."""
    d = daily.reset_index(drop=True)
    if len(d) < 2:
        return []
    o, h, lo, c = (d[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    days = d["ts"].dt.tz_convert(IST).dt.date.to_numpy()
    a = atr(h, lo, c)
    piv = find_swings(h, lo, c, ATR_MULT)
    let = letters(piv, a)
    slip = slippage_fraction(Segment.EQ_DELIVERY, cfg.costs)
    out = []
    for k in range(LENGTH, len(piv)):
        p = piv[k]
        if p.kind != "L" or any(x is None for x in let[k - LENGTH + 1 : k + 1]) or days[p.confirmed] < since:
            continue
        i, s = p.confirmed, p.confirmed + 1
        loc = (c[i] - lo[i]) / (h[i] - lo[i]) if h[i] > lo[i] else 0.5
        up = market_up(days[i])
        stop_pct = (o[s] - p.price) / o[s] * 100 if s < len(o) else math.nan
        for v in variants:
            row = {
                "variant": v.name,
                "symbol": symbol,
                "confirmed": days[i],
                "stop": p.price,
                "close_loc": loc,
            }
            why = ""
            if loc < v.min_close_loc:
                why = "weak close"
            elif v.market != "any" and (up is None or up != (v.market == "up")):
                why = "market filter"
            if why:
                out.append({**row, "status": "skipped", "why": why})
                continue
            if s >= len(o):
                out.append({**row, "status": "pending", "why": ""})
                continue
            if stop_pct <= v.min_stop_pct:
                out.append({**row, "status": "skipped", "why": "stop too close"})
                continue
            t = simulate(
                o, h, lo, c, s, True, p.price, Rule(target_r=v.target_r, max_hold=v.max_hold), slip, cfg
            )
            if t is None:
                out.append({**row, "status": "skipped", "why": "opened below the stop"})
                continue
            status = "open" if t["exit_reason"] == "PERIOD_END" else "closed"
            out.append({**row, **t, "status": status, "why": "", "entry_date": days[s]})
    return out


def counted(trades: pd.DataFrame, variants: list[Variant]) -> pd.DataFrame:
    """Forward scoring: each variant counts only turns confirmed on or after its creation date."""
    if trades.empty:
        return trades
    created = {v.name: date.fromisoformat(v.created) for v in variants if v.created}
    keep = [
        created.get(n) is None or c >= created[n]
        for n, c in zip(trades["variant"], trades["confirmed"], strict=True)
    ]
    return trades[keep]


def scoreboard(
    trades: pd.DataFrame, variants: list[Variant], k: int, resamples: int, seed: int
) -> pd.DataFrame:
    """Per variant: closed trades, win rate, mean R, total R, the day-block lower bound at Bonferroni
    k, the gap to the control, and the status: collecting, retired, or owner review."""
    rows = []
    closed = trades[trades["status"] == "closed"] if len(trades) else trades
    ctrl = closed[closed["variant"] == "control"]["net_r"] if len(closed) else pd.Series(dtype=float)
    for v in variants:
        g = closed[closed["variant"] == v.name] if len(closed) else closed
        r = g["net_r"].to_numpy(dtype=float) if len(g) else np.array([])
        lb = (
            day_block_lower_bound(r, np.asarray(g["confirmed"]), 1 - 0.05 / max(1, k), resamples, seed)
            if len(r) >= 2
            else math.nan
        )
        mean = float(r.mean()) if len(r) else math.nan
        if v.name == "control":
            status = "control"
        elif len(r) < JUDGE_AT:
            status = f"collecting ({len(r)}/{JUDGE_AT})"
        elif lb > 0 and mean > (float(ctrl.mean()) if len(ctrl) else 0.0):
            status = "owner review"
        else:
            status = "retired"
        opn = int(((trades["variant"] == v.name) & (trades["status"] == "open")).sum()) if len(trades) else 0
        rows.append(
            {
                "variant": v.name,
                "origin": v.origin,
                "created": v.created,
                "closed": len(r),
                "open": opn,
                "win_rate": float((r > 0).mean()) if len(r) else math.nan,
                "mean_r": mean,
                "sum_r": float(r.sum()),
                "lower_bound": lb,
                "vs_control": mean - float(ctrl.mean()) if len(r) and len(ctrl) else math.nan,
                "status": status,
            }
        )
    return pd.DataFrame(rows)
