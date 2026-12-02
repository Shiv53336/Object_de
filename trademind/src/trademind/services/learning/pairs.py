"""Zerodha Varsity Module 10: Statistical Pair Trading (rolling OLS spread Z-score).

Pure causal daily simulator: uses close-to-close rolling OLS residuals and return correlations
strictly up to session ``t``, executing entries and exits at session ``t + 1`` open with full
slippage and Zerodha segment charges (``Segment.FUT`` by default for multi-day short legs).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from trademind.services.backtesting.runner import check_split
from trademind.services.market_data.source import DataSource
from trademind.services.paper_broker.costs import compute_costs, slippage_fraction
from trademind.shared.config import AppConfig, CostsConfig
from trademind.shared.enums import Segment

DEFAULT_SECTOR_PAIRS: tuple[tuple[str, str, str], ...] = (
    ("HDFCBANK", "KOTAKBANK", "Bank"),
    ("ICICIBANK", "AXISBANK", "Bank"),
    ("SBIN", "BANKBARODA", "PSU Bank"),
    ("TCS", "INFY", "IT"),
    ("INFY", "WIPRO", "IT"),
    ("HCLTECH", "TECHM", "IT"),
    ("TATASTEEL", "JSWSTEEL", "Metals"),
    ("HINDALCO", "VEDL", "Metals"),
    ("SUNPHARMA", "CIPLA", "Pharma"),
    ("DRREDDY", "CIPLA", "Pharma"),
    ("MARUTI", "M&M", "Auto"),
    ("BAJAJ-AUTO", "HEROMOTOCO", "Auto"),
    ("NTPC", "POWERGRID", "Power"),
    ("BPCL", "IOC", "Oil"),
    ("ONGC", "COALINDIA", "Energy"),
    ("ULTRACEMCO", "AMBUJACEM", "Cement"),
    ("HINDUNILVR", "ITC", "FMCG"),
)


@dataclass(frozen=True)
class PairConfig:
    lookback: int = 60
    z_entry: float = 2.2
    z_exit: float = 0.0
    z_stop: float = 3.2
    min_corr: float = 0.60
    min_corr_exit: float = 0.30
    min_beta: float = 0.1
    max_beta: float = 10.0
    max_ar1_phi: float = 0.95
    max_hold_days: int = 20
    min_sigma_pct: float = 0.004  # 1-sigma spread must be >= 0.4% of stock A so 2-sigma exceeds friction
    wf_min_history: int = 3       # causal pair gate: after N prior trades require positive trailing PnL
    wf_window: int = 6            # trailing closed trades checked for walk-forward pair eligibility
    capital_per_leg: float = 100_000.0
    segment: Segment = Segment.FUT


@dataclass(frozen=True)
class PairTrade:
    pair: str
    sector: str
    sym_a: str
    sym_b: str
    direction: str  # "LONG_SPREAD" | "SHORT_SPREAD"
    entry_date: date
    exit_date: date
    held_days: int
    z_entry: float
    z_exit: float
    corr_entry: float
    beta_entry: float
    qty_a: int
    qty_b: int
    entry_a: float
    exit_a: float
    entry_b: float
    exit_b: float
    exit_reason: str
    gross_pnl: float
    costs: float
    net_pnl: float
    r_multiple: float


def compute_pair_stats(
    close_a: np.ndarray,
    close_b: np.ndarray,
) -> tuple[float, float, float, float, float, float] | None:
    """Compute causal OLS regression ``A = alpha + beta * B`` on a trailing price window.

    Returns ``(alpha, beta, z_score, residual_std, ret_corr, ar1_phi)`` or ``None`` if invalid.
    """
    n = len(close_a)
    if n < 20 or len(close_b) != n:
        return None
    if not (np.all(np.isfinite(close_a)) and np.all(np.isfinite(close_b))):
        return None
    if np.any(close_a <= 0.0) or np.any(close_b <= 0.0):
        return None

    ret_a = np.diff(np.log(close_a))
    ret_b = np.diff(np.log(close_b))
    std_ra = float(np.std(ret_a, ddof=1))
    std_rb = float(np.std(ret_b, ddof=1))
    if std_ra <= 1e-12 or std_rb <= 1e-12:
        return None
    corr = float(np.corrcoef(ret_a, ret_b)[0, 1])
    if not math.isfinite(corr):
        return None

    x_mean = float(np.mean(close_b))
    y_mean = float(np.mean(close_a))
    dx = close_b - x_mean
    dy = close_a - y_mean
    denom = float(np.dot(dx, dx))
    if denom <= 1e-12:
        return None
    beta = float(np.dot(dx, dy) / denom)
    alpha = y_mean - beta * x_mean
    if not (math.isfinite(beta) and math.isfinite(alpha)):
        return None

    resid = close_a - (alpha + beta * close_b)
    r_std = float(np.std(resid, ddof=1))
    if not math.isfinite(r_std) or r_std <= 1e-9:
        return None
    z = float((resid[-1] - np.mean(resid)) / r_std)

    # Lag-1 autocorrelation of residuals checks mean-reverting behavior.
    r0 = resid[:-1]
    r1 = resid[1:]
    denom_ar = float(np.dot(r0, r0))
    phi = float(np.dot(r0, r1) / denom_ar) if denom_ar > 1e-12 else 1.0
    return alpha, beta, z, r_std, corr, phi


def _to_ist_date(ts: pd.Series) -> pd.Series:
    parsed = pd.to_datetime(ts, utc=True)
    return parsed.dt.tz_convert("Asia/Kolkata").dt.date


def align_pair_bars(bars_a: pd.DataFrame, bars_b: pd.DataFrame) -> pd.DataFrame:
    """Inner-join two daily bar DataFrames on session date sorted chronologically."""
    if bars_a.empty or bars_b.empty:
        return pd.DataFrame()
    a = bars_a[["ts", "open", "close"]].copy()
    b = bars_b[["ts", "open", "close"]].copy()
    a["day"] = _to_ist_date(a["ts"])
    b["day"] = _to_ist_date(b["ts"])
    a = a.drop_duplicates(subset=["day"]).rename(columns={"open": "open_a", "close": "close_a"})
    b = b.drop_duplicates(subset=["day"]).rename(columns={"open": "open_b", "close": "close_b"})
    merged = pd.merge(a[["day", "open_a", "close_a"]], b[["day", "open_b", "close_b"]], on="day", how="inner")
    return merged.sort_values("day").reset_index(drop=True)


def _close_pair_trade(
    *,
    pair: str,
    sector: str,
    sym_a: str,
    sym_b: str,
    direction: str,
    entry_date: date,
    exit_date: date,
    held_days: int,
    z_entry: float,
    z_exit: float,
    corr_entry: float,
    beta_entry: float,
    qty_a: int,
    qty_b: int,
    entry_a: float,
    entry_b: float,
    raw_exit_a: float,
    raw_exit_b: float,
    exit_reason: str,
    risk_budget: float,
    slip: float,
    costs_cfg: CostsConfig,
    segment: Segment,
) -> PairTrade:
    if direction == "LONG_SPREAD":
        exit_a = raw_exit_a * (1.0 - slip)
        exit_b = raw_exit_b * (1.0 + slip)
        pnl_a = (exit_a - entry_a) * qty_a
        pnl_b = (entry_b - exit_b) * qty_b
        buy_val = entry_a * qty_a + exit_b * qty_b
        sell_val = exit_a * qty_a + entry_b * qty_b
    else:
        exit_a = raw_exit_a * (1.0 + slip)
        exit_b = raw_exit_b * (1.0 - slip)
        pnl_a = (entry_a - exit_a) * qty_a
        pnl_b = (exit_b - entry_b) * qty_b
        buy_val = exit_a * qty_a + entry_b * qty_b
        sell_val = entry_a * qty_a + exit_b * qty_b

    gross = pnl_a + pnl_b
    leg_costs = compute_costs(segment, buy_val, sell_val, costs_cfg).total
    net = gross - leg_costs
    r_mult = net / risk_budget if risk_budget > 0.0 else 0.0
    return PairTrade(
        pair=pair,
        sector=sector,
        sym_a=sym_a,
        sym_b=sym_b,
        direction=direction,
        entry_date=entry_date,
        exit_date=exit_date,
        held_days=held_days,
        z_entry=z_entry,
        z_exit=z_exit,
        corr_entry=corr_entry,
        beta_entry=beta_entry,
        qty_a=qty_a,
        qty_b=qty_b,
        entry_a=entry_a,
        exit_a=exit_a,
        entry_b=entry_b,
        exit_b=exit_b,
        exit_reason=exit_reason,
        gross_pnl=gross,
        costs=leg_costs,
        net_pnl=net,
        r_multiple=r_mult,
    )


def simulate_pair(
    sym_a: str,
    sym_b: str,
    sector: str,
    aligned: pd.DataFrame,
    start: date,
    end: date,
    costs_cfg: CostsConfig,
    cfg: PairConfig | None = None,
) -> list[PairTrade]:
    """Simulate causal pair trading on pre-aligned daily bars for ``(sym_a, sym_b)``."""
    p = cfg or PairConfig()
    if aligned.empty or len(aligned) <= p.lookback + 2:
        return []

    days = aligned["day"].to_numpy()
    oa = aligned["open_a"].to_numpy(dtype=float)
    ca = aligned["close_a"].to_numpy(dtype=float)
    ob = aligned["open_b"].to_numpy(dtype=float)
    cb = aligned["close_b"].to_numpy(dtype=float)
    slip = slippage_fraction(p.segment, costs_cfg)
    pair_name = f"{sym_a}/{sym_b}"

    trades: list[PairTrade] = []
    pos: dict | None = None
    pending_entry: dict | None = None
    pending_exit: dict | None = None

    n = len(aligned)
    for t in range(p.lookback - 1, n):
        d = days[t]
        if d > end:
            break

        # 1. Execute pending exit at today's open (strict causal fill from t-1 close signal)
        if pending_exit is not None and pos is not None:
            trades.append(
                _close_pair_trade(
                    pair=pair_name,
                    sector=sector,
                    sym_a=sym_a,
                    sym_b=sym_b,
                    direction=pos["direction"],
                    entry_date=pos["entry_date"],
                    exit_date=d,
                    held_days=pos["held_days"],
                    z_entry=pos["z_entry"],
                    z_exit=pending_exit["z"],
                    corr_entry=pos["corr_entry"],
                    beta_entry=pos["beta_entry"],
                    qty_a=pos["qty_a"],
                    qty_b=pos["qty_b"],
                    entry_a=pos["entry_a"],
                    entry_b=pos["entry_b"],
                    raw_exit_a=float(oa[t]),
                    raw_exit_b=float(ob[t]),
                    exit_reason=pending_exit["reason"],
                    risk_budget=pos["risk_budget"],
                    slip=slip,
                    costs_cfg=costs_cfg,
                    segment=p.segment,
                )
            )
            pos = None
            pending_exit = None

        # 2. Execute pending entry at today's open
        if pending_entry is not None and pos is None:
            raw_oa, raw_ob = float(oa[t]), float(ob[t])
            if raw_oa > 0.0 and raw_ob > 0.0:
                qty_a = max(1, int(p.capital_per_leg / raw_oa))
                qty_b = max(1, round(qty_a * pending_entry["beta"]))
                if pending_entry["direction"] == "LONG_SPREAD":
                    fill_a = raw_oa * (1.0 + slip)
                    fill_b = raw_ob * (1.0 - slip)
                else:
                    fill_a = raw_oa * (1.0 - slip)
                    fill_b = raw_ob * (1.0 + slip)
                stop_sigmas = max(0.25, p.z_stop - abs(pending_entry["z"]))
                risk_budget = max(500.0, stop_sigmas * pending_entry["r_std"] * qty_a)
                pos = {
                    "direction": pending_entry["direction"],
                    "entry_date": d,
                    "held_days": 0,
                    "z_entry": pending_entry["z"],
                    "corr_entry": pending_entry["corr"],
                    "beta_entry": pending_entry["beta"],
                    "qty_a": qty_a,
                    "qty_b": qty_b,
                    "entry_a": fill_a,
                    "entry_b": fill_b,
                    "risk_budget": risk_budget,
                }
            pending_entry = None

        if d < start:
            continue

        # 3. Evaluate close-of-day stats purely on trailing window [t - lookback + 1 : t + 1]
        w = slice(t - p.lookback + 1, t + 1)
        stats = compute_pair_stats(ca[w], cb[w])

        if pos is not None:
            pos["held_days"] += 1
            z_now = stats[2] if stats is not None else float("nan")
            corr_now = stats[4] if stats is not None else 0.0
            reason: str | None = None
            if not math.isfinite(z_now):
                reason = "Z_STOP"
            elif pos["direction"] == "LONG_SPREAD" and z_now >= -p.z_exit:
                reason = "MEAN_REVERT"
            elif pos["direction"] == "SHORT_SPREAD" and z_now <= p.z_exit:
                reason = "MEAN_REVERT"
            elif abs(z_now) >= p.z_stop:
                reason = "Z_STOP"
            elif corr_now < p.min_corr_exit:
                reason = "CORR_BREAK"
            elif pos["held_days"] >= p.max_hold_days:
                reason = "TIME"

            if reason is not None:
                is_last = t + 1 >= n or days[t + 1] > end
                if is_last:
                    trades.append(
                        _close_pair_trade(
                            pair=pair_name,
                            sector=sector,
                            sym_a=sym_a,
                            sym_b=sym_b,
                            direction=pos["direction"],
                            entry_date=pos["entry_date"],
                            exit_date=d,
                            held_days=pos["held_days"],
                            z_entry=pos["z_entry"],
                            z_exit=z_now if math.isfinite(z_now) else pos["z_entry"],
                            corr_entry=pos["corr_entry"],
                            beta_entry=pos["beta_entry"],
                            qty_a=pos["qty_a"],
                            qty_b=pos["qty_b"],
                            entry_a=pos["entry_a"],
                            entry_b=pos["entry_b"],
                            raw_exit_a=float(ca[t]),
                            raw_exit_b=float(cb[t]),
                            exit_reason=reason,
                            risk_budget=pos["risk_budget"],
                            slip=slip,
                            costs_cfg=costs_cfg,
                            segment=p.segment,
                        )
                    )
                    pos = None
                else:
                    pending_exit = {"reason": reason, "z": z_now if math.isfinite(z_now) else pos["z_entry"]}
            continue

        # 4. No open position: check fresh entry signal at close `t` (next bar must be in range)
        if stats is None or t + 1 >= n or days[t + 1] > end:
            continue
        _, beta, z_now, r_std, corr, phi = stats
        if not (p.min_beta <= beta <= p.max_beta):
            continue
        if corr < p.min_corr or phi > p.max_ar1_phi or (r_std / float(ca[t])) < p.min_sigma_pct:
            continue
        if not (p.z_entry <= abs(z_now) < p.z_stop):
            continue
        direction = "LONG_SPREAD" if z_now <= -p.z_entry else "SHORT_SPREAD"
        pending_entry = {
            "direction": direction,
            "beta": beta,
            "z": z_now,
            "r_std": r_std,
            "corr": corr,
        }

    # Close any open trade at period end
    if pos is not None:
        end_idx = int(np.searchsorted(days, end, side="right")) - 1
        end_idx = max(0, min(end_idx, n - 1))
        w = slice(max(0, end_idx - p.lookback + 1), end_idx + 1)
        stats = compute_pair_stats(ca[w], cb[w])
        z_fin = stats[2] if stats is not None else pos["z_entry"]
        trades.append(
            _close_pair_trade(
                pair=pair_name,
                sector=sector,
                sym_a=sym_a,
                sym_b=sym_b,
                direction=pos["direction"],
                entry_date=pos["entry_date"],
                exit_date=days[end_idx],
                held_days=pos["held_days"],
                z_entry=pos["z_entry"],
                z_exit=z_fin,
                corr_entry=pos["corr_entry"],
                beta_entry=pos["beta_entry"],
                qty_a=pos["qty_a"],
                qty_b=pos["qty_b"],
                entry_a=pos["entry_a"],
                entry_b=pos["entry_b"],
                raw_exit_a=float(ca[end_idx]),
                raw_exit_b=float(cb[end_idx]),
                exit_reason="PERIOD_END",
                risk_budget=pos["risk_budget"],
                slip=slip,
                costs_cfg=costs_cfg,
                segment=p.segment,
            )
        )
    return trades


def _filter_walkforward_trades(
    trades: list[PairTrade],
    min_history: int,
    window: int,
) -> list[PairTrade]:
    """Keep trades only when a pair's causal prior closed trades (before entry_date) are net positive."""
    if min_history <= 0 or window <= 0:
        return trades
    by_pair: dict[str, list[PairTrade]] = {}
    kept: list[PairTrade] = []
    for tr in sorted(trades, key=lambda x: (x.entry_date, x.exit_date, x.pair)):
        prior = [x for x in by_pair.get(tr.pair, []) if x.exit_date < tr.entry_date]
        if len(prior) < min_history or sum(x.net_pnl for x in prior[-window:]) > 0.0:
            kept.append(tr)
        by_pair.setdefault(tr.pair, []).append(tr)
    return kept


def run_pairs_backtest(
    app_cfg: AppConfig,
    source: DataSource,
    start: date,
    end: date,
    *,
    data_split: str = "research",
    pairs: tuple[tuple[str, str, str], ...] = DEFAULT_SECTOR_PAIRS,
    pair_cfg: PairConfig | None = None,
) -> list[PairTrade]:
    """Load daily bars across sector pairs (with warmup), enforce split guards, and simulate."""
    check_split(app_cfg, start, end, data_split)
    p = pair_cfg or PairConfig()
    warmup_start = start - timedelta(days=max(120, p.lookback * 2 + 30))
    symbols = sorted({s for sym_a, sym_b, _ in pairs for s in (sym_a, sym_b)})
    bars_map = {sym: source.get_bars(sym, "day", warmup_start, end) for sym in symbols}

    all_trades: list[PairTrade] = []
    for sym_a, sym_b, sector in pairs:
        ba = bars_map.get(sym_a)
        bb = bars_map.get(sym_b)
        if ba is None or bb is None or ba.empty or bb.empty:
            continue
        aligned = align_pair_bars(ba, bb)
        all_trades.extend(
            simulate_pair(sym_a, sym_b, sector, aligned, start, end, app_cfg.costs, p)
        )
    all_trades.sort(key=lambda tr: (tr.entry_date, tr.exit_date, tr.pair))
    return _filter_walkforward_trades(all_trades, p.wf_min_history, p.wf_window)


def summarize_pairs(trades: list[PairTrade]) -> dict:
    """Summarize pair-trading performance metrics."""
    if not trades:
        return {
            "trades": 0,
            "win_rate": 0.0,
            "avg_r": 0.0,
            "avg_win_r": 0.0,
            "avg_loss_r": 0.0,
            "max_win_r": 0.0,
            "profit_factor": 0.0,
            "gross_pnl": 0.0,
            "total_costs": 0.0,
            "net_pnl": 0.0,
            "max_drawdown": 0.0,
            "positive_years": 0,
            "total_years": 0,
            "yearly": {},
            "by_pair": {},
        }

    nets = np.array([tr.net_pnl for tr in trades], dtype=float)
    rs = np.array([tr.r_multiple for tr in trades], dtype=float)
    wins = nets > 0.0
    win_rs = rs[wins]
    loss_rs = rs[~wins]
    gross_win = float(np.sum(nets[wins])) if np.any(wins) else 0.0
    gross_loss = float(abs(np.sum(nets[~wins]))) if np.any(~wins) else 0.0

    # Chronological realized equity curve for drawdown
    ordered = sorted(trades, key=lambda tr: (tr.exit_date, tr.entry_date))
    eq = np.cumsum([tr.net_pnl for tr in ordered])
    peak = np.maximum.accumulate(np.concatenate(([0.0], eq)))
    dd = float(np.min(np.concatenate(([0.0], eq)) - peak))

    yearly: dict[int, float] = {}
    by_pair: dict[str, dict[str, float]] = {}
    for tr in ordered:
        yr = tr.exit_date.year
        yearly[yr] = yearly.get(yr, 0.0) + tr.net_pnl
        bp = by_pair.setdefault(tr.pair, {"trades": 0.0, "wins": 0.0, "net_pnl": 0.0})
        bp["trades"] += 1.0
        if tr.net_pnl > 0.0:
            bp["wins"] += 1.0
        bp["net_pnl"] += tr.net_pnl

    return {
        "trades": len(trades),
        "win_rate": float(np.mean(wins)),
        "avg_r": float(np.mean(rs)),
        "avg_win_r": float(np.mean(win_rs)) if len(win_rs) else 0.0,
        "avg_loss_r": float(np.mean(loss_rs)) if len(loss_rs) else 0.0,
        "max_win_r": float(np.max(rs)),
        "profit_factor": gross_win / gross_loss if gross_loss > 0.0 else float("inf"),
        "gross_pnl": float(sum(tr.gross_pnl for tr in trades)),
        "total_costs": float(sum(tr.costs for tr in trades)),
        "net_pnl": float(np.sum(nets)),
        "max_drawdown": dd,
        "positive_years": sum(1 for v in yearly.values() if v > 0.0),
        "total_years": len(yearly),
        "yearly": yearly,
        "by_pair": by_pair,
    }


def format_pairs_report(trades: list[PairTrade]) -> str:
    """Render a compact text table summarizing pair-trading results."""
    s = summarize_pairs(trades)
    if s["trades"] == 0:
        return "Pair trading: 0 trades matched criteria."
    lines = [
        (
            f"Pair Trading: {s['trades']} trades | win={s['win_rate']:.1%} | "
            f"avg={s['avg_r']:+.3f}R (win={s['avg_win_r']:+.2f}R, loss={s['avg_loss_r']:+.2f}R, "
            f"max={s['max_win_r']:+.2f}R) | PF={s['profit_factor']:.2f}"
        ),
        (
            f"P&L: gross=Rs.{s['gross_pnl']:+,.0f} | costs=Rs.{s['total_costs']:,.0f} | "
            f"net=Rs.{s['net_pnl']:+,.0f} | maxDD=Rs.{s['max_drawdown']:,.0f} | "
            f"pos_years={s['positive_years']}/{s['total_years']}"
        ),
        "",
        "By pair:",
    ]
    for pair_name, st in sorted(s["by_pair"].items(), key=lambda kv: -kv[1]["net_pnl"]):
        wr = st["wins"] / st["trades"] if st["trades"] > 0 else 0.0
        lines.append(
            f"  {pair_name:24s} trades={int(st['trades']):3d} "
            f"win={wr:5.1%} net=Rs.{st['net_pnl']:+10,.0f}"
        )
    return "\n".join(lines)
