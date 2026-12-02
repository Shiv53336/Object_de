"""Zerodha Varsity Module 5 & 6 daily index option buying and defined-risk debit spread simulator.

All strategies use causal daily signals at session ``t`` close and execute at session ``t + 1`` open
on liquid contracts from ``index_options.parquet``, with Zerodha ``Segment.OPT`` charges and slippage.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from trademind.services.backtesting.runner import check_split
from trademind.services.fo.expiry import REF_LOT
from trademind.services.market_data.source import DataSource
from trademind.services.paper_broker.costs import compute_costs, slippage_fraction
from trademind.services.strategy_engine.swing.indicators import atr, ema, supertrend
from trademind.shared.config import AppConfig, CostsConfig
from trademind.shared.enums import Segment

OPTION_STRATEGIES = (
    "long_option_trend",
    "debit_spread_trend",
    "long_straddle_squeeze",
)

UNDERLYING_BAR_SYMBOL = {
    "NIFTY": "NIFTY 50",
    "BANKNIFTY": "NIFTY BANK",
}


@dataclass(frozen=True)
class OptionBacktestConfig:
    strategy: str = "debit_spread_trend"  # long_option_trend | debit_spread_trend | long_straddle_squeeze
    min_dte: int = 8
    max_dte: int = 35
    exit_dte: int = 1
    spread_width_pct: float = 0.015  # ~1.5% OTM short strike for Bull Call / Bear Put Spread
    stop_loss_pct: float = 0.50      # 50% of premium / debit paid
    target_pct: float | None = None  # optional profit-take multiple on debit/premium (e.g. 0.80)
    max_hold_days: int = 15
    st_period: int = 10
    st_mult: float = 3.0
    squeeze_atr_window: int = 120
    squeeze_pct_rank: float = 0.20   # bottom 20% ATR% triggers long_straddle_squeeze
    straddle_target_pct: float = 0.35
    straddle_stop_pct: float = 0.30
    straddle_max_hold: int = 10
    lots: int = 1


@dataclass(frozen=True)
class OptionTrade:
    strategy: str
    symbol: str
    structure: str   # LONG_CE | LONG_PE | BULL_CALL_SPREAD | BEAR_PUT_SPREAD | LONG_STRADDLE
    expiry: date
    entry_date: date
    exit_date: date
    held_days: int
    lot_qty: int
    strikes: str
    entry_debit_pts: float
    exit_value_pts: float
    exit_reason: str
    gross_pnl: float
    costs: float
    net_pnl: float
    r_multiple: float  # net_pnl / (entry_debit_pts * stop_pct * lot_qty)


def _compute_signals(
    bars: pd.DataFrame,
    cfg: OptionBacktestConfig,
) -> pd.DataFrame:
    """Compute causal daily trend and squeeze signals indexed by session date."""
    df = bars.sort_values("ts").reset_index(drop=True).copy()
    df["day"] = pd.to_datetime(df["ts"], utc=True).dt.tz_convert("Asia/Kolkata").dt.date
    h = df["high"].to_numpy(dtype=float)
    lo = df["low"].to_numpy(dtype=float)
    c = df["close"].to_numpy(dtype=float)

    e20 = ema(c, 20)
    e50 = ema(c, 50)
    _, st_dir = supertrend(h, lo, c, cfg.st_period, cfg.st_mult)
    a14 = atr(h, lo, c, 14)
    atr_pct = np.where(c > 0.0, a14 / c, np.nan)

    n = len(df)
    prev_dir = np.roll(st_dir, 1)
    prev_dir[0] = 0

    bull_flip = (e20 > e50) & (st_dir == 1) & (prev_dir == -1)
    bear_flip = (e20 < e50) & (st_dir == -1) & (prev_dir == 1)

    squeeze = np.zeros(n, dtype=bool)
    w = cfg.squeeze_atr_window
    for i in range(w, n):
        win = atr_pct[i - w + 1 : i + 1]
        if np.all(np.isfinite(win)):
            rank = float(np.mean(win <= atr_pct[i]))
            # Trigger on fresh entry into bottom quantile squeeze while not already triggered yesterday
            if rank <= cfg.squeeze_pct_rank:
                squeeze[i] = True

    df["st_dir"] = st_dir
    df["bull_flip"] = bull_flip
    df["bear_flip"] = bear_flip
    df["squeeze"] = squeeze & (~np.roll(squeeze, 1))
    return df.set_index("day")


def _build_quote_map(
    opts_sym: pd.DataFrame,
    start: date,
    end: date,
) -> tuple[
    dict[tuple[date, date, float, str], tuple[float, float, float]],
    dict[date, list[tuple[date, float, str, float, float]]],
]:
    """Index option rows by ``(date, expiry, strike, opt) -> (open, close, volume)``
    and by ``date -> list[(expiry, strike, opt, close, volume)]``."""
    sub = opts_sym[(opts_sym["date_d"] >= start) & (opts_sym["date_d"] <= end)]
    qmap: dict[tuple[date, date, float, str], tuple[float, float, float]] = {}
    by_day: dict[date, list[tuple[date, float, str, float, float]]] = {}
    for r in sub.itertuples(index=False):
        key = (r.date_d, r.exp_d, float(r.strike), str(r.opt))
        op, cl, vol = float(r.open), float(r.close), float(r.volume)
        qmap[key] = (op, cl, vol)
        if cl > 0.0 and vol > 0.0:
            by_day.setdefault(r.date_d, []).append((r.exp_d, float(r.strike), str(r.opt), cl, vol))
    return qmap, by_day


def _pick_legs(
    strategy: str,
    day_rows: list[tuple[date, float, str, float, float]],
    day: date,
    spot: float,
    bull_flip: bool,
    bear_flip: bool,
    squeeze: bool,
    cfg: OptionBacktestConfig,
) -> tuple[str, date, list[tuple[float, str, int]]] | None:
    """Select liquid expiry & legs ``(strike, opt, sign)`` (+1 long, -1 short)."""
    candidates = [r for r in day_rows if cfg.min_dte <= (r[0] - day).days <= cfg.max_dte]
    if not candidates:
        return None
    expiries = sorted({r[0] for r in candidates})
    chosen_exp = expiries[0]
    exp_rows = [r for r in candidates if r[0] == chosen_exp]

    def closest_strike(opt_type: str, target_k: float) -> float | None:
        pool = [r[1] for r in exp_rows if r[2] == opt_type]
        if not pool:
            return None
        return min(pool, key=lambda k: (abs(k - target_k), k))

    if strategy == "long_option_trend":
        if bull_flip:
            k = closest_strike("CE", spot)
            return ("LONG_CE", chosen_exp, [(k, "CE", 1)]) if k is not None else None
        if bear_flip:
            k = closest_strike("PE", spot)
            return ("LONG_PE", chosen_exp, [(k, "PE", 1)]) if k is not None else None
        return None

    if strategy == "debit_spread_trend":
        if bull_flip:
            k_long = closest_strike("CE", spot)
            k_short = closest_strike("CE", spot * (1.0 + cfg.spread_width_pct))
            if k_long is not None and k_short is not None and k_short > k_long:
                return ("BULL_CALL_SPREAD", chosen_exp, [(k_long, "CE", 1), (k_short, "CE", -1)])
        if bear_flip:
            k_long = closest_strike("PE", spot)
            k_short = closest_strike("PE", spot * (1.0 - cfg.spread_width_pct))
            if k_long is not None and k_short is not None and k_short < k_long:
                return ("BEAR_PUT_SPREAD", chosen_exp, [(k_long, "PE", 1), (k_short, "PE", -1)])
        return None

    if strategy == "long_straddle_squeeze" and squeeze:
        ce_pool = {r[1] for r in exp_rows if r[2] == "CE"}
        pe_pool = {r[1] for r in exp_rows if r[2] == "PE"}
        common = sorted(ce_pool & pe_pool)
        if not common:
            return None
        k_atm = min(common, key=lambda k: abs(k - spot))
        return ("LONG_STRADDLE", chosen_exp, [(k_atm, "CE", 1), (k_atm, "PE", 1)])

    return None


def _close_option_trade(
    *,
    strategy: str,
    symbol: str,
    structure: str,
    expiry: date,
    entry_date: date,
    exit_date: date,
    held_days: int,
    lot_qty: int,
    legs: list[tuple[float, str, int, float]],  # (strike, opt, sign, entry_fill)
    exit_raw_prices: list[float],
    exit_reason: str,
    slip: float,
    costs_cfg: CostsConfig,
    stop_pct: float,
) -> OptionTrade:
    gross = 0.0
    total_costs = 0.0
    entry_debit = 0.0
    exit_val = 0.0
    for (_, _, sign, entry_fill), raw_x in zip(legs, exit_raw_prices, strict=True):
        if sign > 0:
            x_fill = max(0.05, raw_x * (1.0 - slip))
            gross += (x_fill - entry_fill) * lot_qty
            c = compute_costs(Segment.OPT, entry_fill * lot_qty, x_fill * lot_qty, costs_cfg).total
            entry_debit += entry_fill
            exit_val += x_fill
        else:
            x_fill = max(0.05, raw_x * (1.0 + slip))
            gross += (entry_fill - x_fill) * lot_qty
            c = compute_costs(Segment.OPT, x_fill * lot_qty, entry_fill * lot_qty, costs_cfg).total
            entry_debit -= entry_fill
            exit_val -= x_fill
        total_costs += c

    net = gross - total_costs
    risk_rupees = max(100.0, abs(entry_debit) * stop_pct * lot_qty)
    strikes = "/".join(f"{int(k)}{opt}" for k, opt, _, _ in legs)
    return OptionTrade(
        strategy=strategy,
        symbol=symbol,
        structure=structure,
        expiry=expiry,
        entry_date=entry_date,
        exit_date=exit_date,
        held_days=held_days,
        lot_qty=lot_qty,
        strikes=strikes,
        entry_debit_pts=entry_debit,
        exit_value_pts=exit_val,
        exit_reason=exit_reason,
        gross_pnl=gross,
        costs=total_costs,
        net_pnl=net,
        r_multiple=net / risk_rupees,
    )


def simulate_options_symbol(
    symbol: str,
    opts_sym: pd.DataFrame,
    underlying_bars: pd.DataFrame,
    start: date,
    end: date,
    costs_cfg: CostsConfig,
    cfg: OptionBacktestConfig | None = None,
) -> list[OptionTrade]:
    """Simulate a Varsity option strategy causally for one index (``NIFTY`` or ``BANKNIFTY``)."""
    p = cfg or OptionBacktestConfig()
    if p.strategy not in OPTION_STRATEGIES:
        raise ValueError(f"unknown option strategy {p.strategy!r}")
    if opts_sym.empty or underlying_bars.empty:
        return []

    sig_df = _compute_signals(underlying_bars, p)
    df_opt = opts_sym.copy()
    if "date_d" not in df_opt.columns:
        df_opt["date_d"] = pd.to_datetime(df_opt["date"]).dt.date
    if "exp_d" not in df_opt.columns:
        df_opt["exp_d"] = pd.to_datetime(df_opt["expiry"]).dt.date
    qmap, by_day = _build_quote_map(df_opt, start, end)

    sessions = [d for d in sig_df.index if start <= d <= end and d in by_day]
    if len(sessions) < 2:
        return []

    lot_qty = REF_LOT[symbol] * p.lots
    slip = slippage_fraction(Segment.OPT, costs_cfg)
    trades: list[OptionTrade] = []
    pos: dict | None = None
    pending_entry: dict | None = None
    pending_exit_reason: str | None = None

    stop_pct = p.straddle_stop_pct if p.strategy == "long_straddle_squeeze" else p.stop_loss_pct
    target_pct = p.straddle_target_pct if p.strategy == "long_straddle_squeeze" else p.target_pct
    max_hold = p.straddle_max_hold if p.strategy == "long_straddle_squeeze" else p.max_hold_days

    for idx, d in enumerate(sessions):
        # 1. Execute pending exit at today's open
        if pending_exit_reason is not None and pos is not None:
            raw_opens: list[float] = []
            valid_open = True
            for k, opt, _, _, prev_cl in pos["legs"]:
                q = qmap.get((d, pos["expiry"], k, opt))
                if q is not None and q[0] > 0.0:
                    raw_opens.append(q[0])
                elif q is not None and q[1] > 0.0:
                    raw_opens.append(q[1])
                else:
                    valid_open = False
                    raw_opens.append(prev_cl)
            exit_px = raw_opens if valid_open else [leg[4] for leg in pos["legs"]]
            trades.append(
                _close_option_trade(
                    strategy=p.strategy,
                    symbol=symbol,
                    structure=pos["structure"],
                    expiry=pos["expiry"],
                    entry_date=pos["entry_date"],
                    exit_date=d,
                    held_days=pos["held_days"],
                    lot_qty=lot_qty,
                    legs=[(k, opt, sgn, ef) for k, opt, sgn, ef, _ in pos["legs"]],
                    exit_raw_prices=exit_px,
                    exit_reason=pending_exit_reason,
                    slip=slip,
                    costs_cfg=costs_cfg,
                    stop_pct=stop_pct,
                )
            )
            pos = None
            pending_exit_reason = None

        # 2. Execute pending entry at today's open
        if pending_entry is not None and pos is None:
            fills = []
            net_debit = 0.0
            ok = True
            exp_d = pending_entry["expiry"]
            for k, opt, sgn in pending_entry["legs"]:
                q = qmap.get((d, exp_d, k, opt))
                if q is None or q[0] <= 0.0 or q[2] <= 0.0:
                    ok = False
                    break
                fill_px = q[0] * (1.0 + slip) if sgn > 0 else max(0.05, q[0] * (1.0 - slip))
                net_debit += sgn * fill_px
                cl_px = q[1] if q[1] > 0.0 else q[0]
                fills.append([k, opt, sgn, fill_px, cl_px])
            # Sanity check: net debit must be positive and below max spread width
            max_width = float("inf")
            if pending_entry["structure"] in ("BULL_CALL_SPREAD", "BEAR_PUT_SPREAD"):
                max_width = abs(pending_entry["legs"][0][0] - pending_entry["legs"][1][0])
            if ok and 0.5 < net_debit < max_width:
                pos = {
                    "structure": pending_entry["structure"],
                    "expiry": exp_d,
                    "entry_date": d,
                    "held_days": 0,
                    "net_debit": net_debit,
                    "legs": fills,
                    "max_width": max_width,
                }
            pending_entry = None

        row = sig_df.loc[d]
        st_dir = int(row["st_dir"])

        # 3. Manage open position at close `d`
        if pos is not None:
            pos["held_days"] += 1
            cur_val = 0.0
            for leg in pos["legs"]:
                q = qmap.get((d, pos["expiry"], leg[0], leg[1]))
                if q is not None and q[1] > 0.0:
                    leg[4] = q[1]
                cur_val += leg[2] * leg[4]

            dte_now = (pos["expiry"] - d).days
            pnl_pct = (cur_val - pos["net_debit"]) / pos["net_debit"]
            reason: str | None = None
            if pnl_pct <= -stop_pct:
                reason = "STOP"
            elif target_pct is not None and pnl_pct >= target_pct:
                reason = "TARGET"
            elif pos["structure"] in ("LONG_CE", "BULL_CALL_SPREAD") and st_dir == -1:
                reason = "TREND_FLIP"
            elif pos["structure"] in ("LONG_PE", "BEAR_PUT_SPREAD") and st_dir == 1:
                reason = "TREND_FLIP"
            elif (
                math.isfinite(pos["max_width"])
                and cur_val >= 0.80 * pos["max_width"]
                and pos["structure"] in ("BULL_CALL_SPREAD", "BEAR_PUT_SPREAD")
            ):
                reason = "SPREAD_CAP"
            elif dte_now <= p.exit_dte:
                reason = "EXPIRY_EXIT"
            elif pos["held_days"] >= max_hold:
                reason = "TIME"

            if reason is not None:
                is_last = idx + 1 >= len(sessions) or d >= pos["expiry"]
                if is_last:
                    trades.append(
                        _close_option_trade(
                            strategy=p.strategy,
                            symbol=symbol,
                            structure=pos["structure"],
                            expiry=pos["expiry"],
                            entry_date=pos["entry_date"],
                            exit_date=d,
                            held_days=pos["held_days"],
                            lot_qty=lot_qty,
                            legs=[(leg[0], leg[1], leg[2], leg[3]) for leg in pos["legs"]],
                            exit_raw_prices=[leg[4] for leg in pos["legs"]],
                            exit_reason=reason,
                            slip=slip,
                            costs_cfg=costs_cfg,
                            stop_pct=stop_pct,
                        )
                    )
                    pos = None
                else:
                    pending_exit_reason = reason
            continue

        # 4. No position: check entry signal on close `d`
        if idx + 1 >= len(sessions):
            continue
        picked = _pick_legs(
            p.strategy,
            by_day[d],
            d,
            float(row["close"]),
            bool(row["bull_flip"]),
            bool(row["bear_flip"]),
            bool(row["squeeze"]),
            p,
        )
        if picked is not None:
            structure, exp_d, legs = picked
            pending_entry = {"structure": structure, "expiry": exp_d, "legs": legs}

    if pos is not None:
        trades.append(
            _close_option_trade(
                strategy=p.strategy,
                symbol=symbol,
                structure=pos["structure"],
                expiry=pos["expiry"],
                entry_date=pos["entry_date"],
                exit_date=sessions[-1],
                held_days=pos["held_days"],
                lot_qty=lot_qty,
                legs=[(leg[0], leg[1], leg[2], leg[3]) for leg in pos["legs"]],
                exit_raw_prices=[leg[4] for leg in pos["legs"]],
                exit_reason="PERIOD_END",
                slip=slip,
                costs_cfg=costs_cfg,
                stop_pct=stop_pct,
            )
        )
    return trades


def run_options_backtest(
    cfg: AppConfig,
    day_source: DataSource,
    opts_df: pd.DataFrame,
    start: date,
    end: date,
    *,
    data_split: str = "research",
    opt_cfg: OptionBacktestConfig | None = None,
    symbols: tuple[str, ...] = ("NIFTY", "BANKNIFTY"),
) -> list[OptionTrade]:
    """Run causal option buying / debit spread backtest across NSE index option data."""
    check_split(cfg, start, end, data_split)
    p = opt_cfg or OptionBacktestConfig()
    warmup_start = start - timedelta(days=300)
    all_trades: list[OptionTrade] = []

    df = opts_df.copy()
    if not df.empty:
        df["date_d"] = pd.to_datetime(df["date"]).dt.date
        df["exp_d"] = pd.to_datetime(df["expiry"]).dt.date

    for sym in symbols:
        bar_sym = UNDERLYING_BAR_SYMBOL[sym]
        bars = day_source.get_bars(bar_sym, "day", warmup_start, end)
        sub_opts = df[df["symbol"] == sym] if not df.empty else df
        all_trades.extend(
            simulate_options_symbol(sym, sub_opts, bars, start, end, cfg.costs, p)
        )
    all_trades.sort(key=lambda tr: (tr.entry_date, tr.exit_date, tr.symbol))
    return all_trades


def summarize_options(trades: list[OptionTrade]) -> dict:
    """Compute aggregate metrics for option strategy trades."""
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
            "by_structure": {},
        }

    nets = np.array([t.net_pnl for t in trades], dtype=float)
    rs = np.array([t.r_multiple for t in trades], dtype=float)
    wins = nets > 0.0
    ordered = sorted(trades, key=lambda t: (t.exit_date, t.entry_date))
    eq = np.cumsum([t.net_pnl for t in ordered])
    peak = np.maximum.accumulate(np.concatenate(([0.0], eq)))
    dd = float(np.min(np.concatenate(([0.0], eq)) - peak))
    gross_win = float(np.sum(nets[wins])) if np.any(wins) else 0.0
    gross_loss = float(abs(np.sum(nets[~wins]))) if np.any(~wins) else 0.0

    yearly: dict[int, float] = {}
    by_struct: dict[str, dict[str, float]] = {}
    for tr in ordered:
        yr = tr.exit_date.year
        yearly[yr] = yearly.get(yr, 0.0) + tr.net_pnl
        bs = by_struct.setdefault(tr.structure, {"trades": 0.0, "wins": 0.0, "net_pnl": 0.0})
        bs["trades"] += 1.0
        if tr.net_pnl > 0.0:
            bs["wins"] += 1.0
        bs["net_pnl"] += tr.net_pnl

    return {
        "trades": len(trades),
        "win_rate": float(np.mean(wins)),
        "avg_r": float(np.mean(rs)),
        "avg_win_r": float(np.mean(rs[wins])) if np.any(wins) else 0.0,
        "avg_loss_r": float(np.mean(rs[~wins])) if np.any(~wins) else 0.0,
        "max_win_r": float(np.max(rs)),
        "profit_factor": gross_win / gross_loss if gross_loss > 0.0 else float("inf"),
        "gross_pnl": float(sum(t.gross_pnl for t in trades)),
        "total_costs": float(sum(t.costs for t in trades)),
        "net_pnl": float(np.sum(nets)),
        "max_drawdown": dd,
        "positive_years": sum(1 for v in yearly.values() if v > 0.0),
        "total_years": len(yearly),
        "yearly": yearly,
        "by_structure": by_struct,
    }


def format_options_report(trades: list[OptionTrade], label: str = "Options") -> str:
    """Format compact option backtest summary."""
    s = summarize_options(trades)
    if s["trades"] == 0:
        return f"{label}: 0 trades matched criteria."
    lines = [
        (
            f"{label}: {s['trades']} trades | win={s['win_rate']:.1%} | "
            f"avg={s['avg_r']:+.3f}R (win={s['avg_win_r']:+.2f}R, loss={s['avg_loss_r']:+.2f}R, "
            f"max={s['max_win_r']:+.2f}R) | PF={s['profit_factor']:.2f}"
        ),
        (
            f"P&L: gross=Rs.{s['gross_pnl']:+,.0f} | costs=Rs.{s['total_costs']:,.0f} | "
            f"net=Rs.{s['net_pnl']:+,.0f} | maxDD=Rs.{s['max_drawdown']:,.0f} | "
            f"pos_years={s['positive_years']}/{s['total_years']}"
        ),
    ]
    for struct, st in sorted(s["by_structure"].items()):
        wr = st["wins"] / st["trades"] if st["trades"] > 0 else 0.0
        lines.append(
            f"  {struct:18s} trades={int(st['trades']):3d} win={wr:5.1%} net=Rs.{st['net_pnl']:+10,.0f}"
        )
    return "\n".join(lines)
