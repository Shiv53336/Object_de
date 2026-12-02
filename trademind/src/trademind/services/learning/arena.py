"""T34 closed loop: multi-generation hypothesis evolution, causal exit adaptation, and forward
scoring (D53+).

A **variant** is a fixed rule over daily long swing turns: entry filters (close location, stop
distance, S/R level touches, stock trend, market regime) and causal exit rules (target R, max hold,
breakeven stop at +R, ATR trailing stop). Variants are generated or evolved from diagnoses, frozen
with their creation date, and counted only on turns confirmed from that date.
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

from trademind.services.learning.diagnose import Diagnosis, diagnose, propose
from trademind.services.learning.validation import day_block_lower_bound
from trademind.services.paper_broker.costs import compute_costs, slippage_fraction
from trademind.services.patterns.levels import touches_at
from trademind.services.patterns.swings import ATR_MULT, atr, find_swings
from trademind.services.patterns.words import LENGTH, Rule, excursions, letters, simulate
from trademind.shared.clock import IST
from trademind.shared.config import AppConfig
from trademind.shared.enums import Segment

JUDGE_AT = 100  # closed trades before a variant is judged
MAX_PER_ROUND = 6  # new variants the loop may add in one round (the test budget)
STRONG_CLOSE, WIDE_STOP = 2 / 3, 2.0
NEAR_TARGET, LONG_HOLD = 1.5, 40
BE_COST_BUFFER = 0.0025  # ~0.25% buffer above entry to cover delivery STT + DP on breakeven stop


@dataclass(frozen=True)
class Variant:
    name: str
    min_close_loc: float = 0.0  # confirmation-day close location in its range
    min_stop_pct: float = 0.0  # stop more than this % below the entry open
    market: str = "any"  # any | up | down: the Nifty vs its 200-day average on the confirmation day
    target_r: float = 2.0  # 0.0 disables fixed target (used with trailing stop)
    max_hold: int = 20
    min_level_touches: int = 0  # minimum prior swing touches near stop level
    stock_trend: str = "any"  # any | up | down: stock close vs its 200-day average
    breakeven_at_r: float = 0.0  # >0: move stop to breakeven+costs after bar close reaches +X R
    trail_atr_mult: float = 0.0  # >0: trail stop at close - X * ATR14 at bar close when profitable
    parent: str = ""
    generation: int = 0
    origin: str = ""
    created: str = ""

    def key(self) -> str:
        base = (
            f"{self.min_close_loc:.3f}|{self.min_stop_pct:.1f}|{self.market}|{self.target_r:.2f}|"
            f"{self.max_hold}"
        )
        if (
            self.min_level_touches == 0
            and self.stock_trend == "any"
            and self.breakeven_at_r == 0.0
            and self.trail_atr_mult == 0.0
        ):
            return base
        return (
            f"{base}|{self.min_level_touches}|{self.stock_trend}|"
            f"{self.breakeven_at_r:.2f}|{self.trail_atr_mult:.2f}"
        )


def generate(d: Diagnosis, today: date) -> list[Variant]:
    """Round-1 proposals from a diagnosis: the control, then one variant per problem found, then
    the entry fix combined with the market fix."""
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


def _mutations_for(parent: Variant, d: Diagnosis, today: str) -> list[Variant]:
    """Generate targeted child mutations for a parent variant based on its own diagnosis."""
    gen = parent.generation + 1
    out: list[Variant] = []
    giveback = 0.0 if d.giveback is None else d.giveback
    reach_1r = 0.0 if d.reach_1r is None else d.reach_1r
    reach_2r = 1.0 if d.reach_2r is None else d.reach_2r
    trap = 0.0 if d.trap is None else d.trap
    time_exit = 0.0 if d.time_exit is None else d.time_exit

    if parent.breakeven_at_r == 0.0 and (giveback >= 0.08 or reach_1r >= 0.35):
        out.append(
            replace(
                parent,
                name=f"{parent.name}+be1",
                breakeven_at_r=1.0,
                parent=parent.name,
                generation=gen,
                origin="lock in +1R winners",
                created=today,
            )
        )
    if parent.trail_atr_mult == 0.0 and (giveback >= 0.08 or reach_2r < 0.25):
        out.append(
            replace(
                parent,
                name=f"{parent.name}+trail2",
                target_r=0.0,
                trail_atr_mult=2.0,
                parent=parent.name,
                generation=gen,
                origin="ATR trail instead of fixed 2R",
                created=today,
            )
        )
    if parent.min_level_touches == 0 and trap >= 0.25:
        out.append(
            replace(
                parent,
                name=f"{parent.name}+lvl1",
                min_level_touches=1,
                parent=parent.name,
                generation=gen,
                origin="require prior S/R level touch",
                created=today,
            )
        )
    if parent.stock_trend == "any" and (
        trap >= 0.25 or (d.stock_up_r is not None and d.stock_down_r is not None)
    ):
        st_better = "down" if (d.stock_down_r or 0.0) > (d.stock_up_r or 0.0) else "up"
        out.append(
            replace(
                parent,
                name=f"{parent.name}+stk_{st_better}",
                stock_trend=st_better,
                parent=parent.name,
                generation=gen,
                origin=f"stock {st_better} vs SMA200",
                created=today,
            )
        )
    if parent.target_r >= 2.0 and reach_2r < 0.25 and time_exit >= 0.35:
        out.append(
            replace(
                parent,
                name=f"{parent.name}+t1.2",
                target_r=1.2,
                parent=parent.name,
                generation=gen,
                origin="nearer 1.2R target",
                created=today,
            )
        )
    elif parent.target_r > 1.2 and parent.trail_atr_mult == 0.0 and reach_2r < 0.25:
        out.append(
            replace(
                parent,
                name=f"{parent.name}+t1.2",
                target_r=1.2,
                parent=parent.name,
                generation=gen,
                origin="nearer 1.2R target",
                created=today,
            )
        )
    if (
        parent.market == "any"
        and d.up_r is not None
        and d.down_r is not None
        and abs(d.up_r - d.down_r) >= 0.1
    ):
        better = "down" if d.down_r > d.up_r else "up"
        out.append(
            replace(
                parent,
                name=f"{parent.name}+mkt_{better}",
                market=better,
                parent=parent.name,
                generation=gen,
                origin="depends on the market regime",
                created=today,
            )
        )
    return out


def evolve(
    existing: list[Variant],
    trades: pd.DataFrame,
    base_diag: Diagnosis,
    today: date,
    max_new: int = MAX_PER_ROUND,
    min_parent_trades: int = 20,
) -> list[Variant]:
    """Multi-generation evolution: seed from `generate` on Round 1, then rank surviving variants
    on their own trades, diagnose their remaining bottlenecks, and mutate the top parents."""
    if not existing:
        return generate(base_diag, today)
    closed = trades[trades["status"] == "closed"] if len(trades) and "status" in trades else trades
    ranked: list[tuple[float, Variant, Diagnosis]] = []
    for v in existing:
        g = closed[closed["variant"] == v.name] if len(closed) else pd.DataFrame()
        if len(g) >= min_parent_trades:
            d = diagnose(g, v.name)
            ranked.append((d.net_r, v, d))
    if not ranked:
        # Before forward trades reach min_parent_trades, mutate from the baseline/entry parents
        parents = [v for v in existing if v.name in ("entry", "control")][:2] or existing[:2]
        candidates = [c for p in parents for c in _mutations_for(p, base_diag, today.isoformat())]
    else:
        ranked.sort(key=lambda x: x[0], reverse=True)
        candidates = [
            c for _, p, d in ranked[:2] for c in _mutations_for(p, d, today.isoformat())
        ]
    known_keys = {v.key() for v in existing}
    known_names = {v.name for v in existing}
    fresh: list[Variant] = []
    for c in candidates:
        if c.key() in known_keys:
            continue
        name = c.name if c.name not in known_names else f"{c.name}_g{c.generation}"
        if name in known_names:
            continue
        known_keys.add(c.key())
        known_names.add(name)
        fresh.append(replace(c, name=name))
        if len(fresh) >= max_new:
            break
    return merge(existing, fresh)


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


def simulate_variant(
    o: np.ndarray,
    h: np.ndarray,
    lo: np.ndarray,
    c: np.ndarray,
    a: np.ndarray,
    start: int,
    stop: float,
    v: Variant,
    slip: float,
    cfg: AppConfig,
) -> dict | None:
    """Simulate a long trade for Variant `v`. Delegates to `words.simulate` for static brackets,
    and runs strictly causal bar-close stop updates for breakeven / ATR-trailing variants."""
    if v.breakeven_at_r <= 0.0 and v.trail_atr_mult <= 0.0 and v.target_r > 0.0:
        rule = Rule(target_r=v.target_r, max_hold=v.max_hold)
        return simulate(o, h, lo, c, start, True, stop, rule, slip, cfg)
    if start >= len(o):
        return None
    entry = o[start] * (1 + slip)
    init_rpu = entry - stop
    if init_rpu <= 0 or (o[start] - stop) <= 0:
        return None
    rule = Rule(target_r=v.target_r, max_hold=v.max_hold)
    qty = min(math.floor(rule.risk_inr / init_rpu), math.floor(rule.max_notional_inr / entry))
    if qty < 1:
        return None
    target = entry + v.target_r * init_rpu if v.target_r > 0.0 else math.inf
    active_stop = stop
    raw, reason, k = c[-1], "PERIOD_END", len(o) - 1
    for k in range(start, min(len(o), start + v.max_hold)):
        first = k > start
        if first and o[k] <= active_stop:
            raw, reason = o[k], "STOP"
        elif lo[k] <= active_stop:
            raw, reason = active_stop, "STOP"
        elif first and o[k] >= target:
            raw, reason = o[k], "TARGET"
        elif h[k] >= target:
            raw, reason = target, "TARGET"
        if reason in ("STOP", "TARGET"):
            break
        if k == start + v.max_hold - 1:
            raw, reason = c[k], "TIME"
            break
        # Strictly causal: stop updates at close of bar k apply only to bar k+1 onward.
        if v.breakeven_at_r > 0.0 and (c[k] - entry) / init_rpu >= v.breakeven_at_r:
            active_stop = max(active_stop, entry * (1 + 2 * slip + BE_COST_BUFFER))
        if v.trail_atr_mult > 0.0 and c[k] > entry and np.isfinite(a[k]) and a[k] > 0:
            active_stop = max(active_stop, float(c[k] - v.trail_atr_mult * a[k]))
    mfe, mae = excursions(h, lo, start, k, True, entry, init_rpu, reason, active_stop, target)
    exit_price = raw * (1 - slip)
    gross = (exit_price - entry) * qty
    cost = compute_costs(Segment.EQ_DELIVERY, entry * qty, exit_price * qty, cfg.costs).total
    risk = init_rpu * qty
    return {
        "entry": entry,
        "stop": stop,
        "target": target if math.isfinite(target) else math.nan,
        "exit": exit_price,
        "exit_reason": reason,
        "days_held": k - start + 1,
        "mfe_r": mfe,
        "mae_r": mae,
        "gross_r": gross / risk,
        "cost_r": cost / risk,
        "net_r": (gross - cost) / risk,
        "risk_pct": init_rpu / entry * 100,
    }


def scan(
    daily: pd.DataFrame,
    symbol: str,
    cfg: AppConfig,
    since: date,
    variants: list[Variant],
    market_up: Callable[[date], bool | None],
    *,
    stock_up: Callable[[date], bool | None] | None = None,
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
        su = stock_up(days[i]) if stock_up is not None else None
        touches = touches_at(p, piv, a, p.confirmed)
        stop_pct = (o[s] - p.price) / o[s] * 100 if s < len(o) else math.nan
        for v in variants:
            row = {
                "variant": v.name,
                "symbol": symbol,
                "confirmed": days[i],
                "stop": p.price,
                "close_loc": loc,
                "level_touches": touches,
                "market_up": up,
                "stock_up": su,
            }
            why = ""
            if loc < v.min_close_loc:
                why = "weak close"
            elif v.min_level_touches > 0 and touches < v.min_level_touches:
                why = "no S/R level"
            elif v.market != "any" and (up is None or up != (v.market == "up")):
                why = "market filter"
            elif v.stock_trend != "any" and (su is None or su != (v.stock_trend == "up")):
                why = "stock trend filter"
            if why:
                out.append({**row, "status": "skipped", "why": why})
                continue
            if s >= len(o):
                out.append({**row, "status": "pending", "why": ""})
                continue
            if stop_pct <= v.min_stop_pct:
                out.append({**row, "status": "skipped", "why": "stop too close"})
                continue
            t = simulate_variant(o, h, lo, c, a, s, p.price, v, slip, cfg)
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
    trades: pd.DataFrame,
    variants: list[Variant],
    k: int,
    resamples: int,
    seed: int,
    min_judge: int = JUDGE_AT,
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
        elif len(r) < min_judge:
            status = f"collecting ({len(r)}/{min_judge})"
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
