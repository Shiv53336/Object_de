"""Tests for Zerodha Varsity-aligned strategies: indicators, swing strategies, and pairs."""

from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from typer.testing import CliRunner

from trademind.cli import app
from trademind.services.fo.options import (
    OptionBacktestConfig,
    format_options_report,
    run_options_backtest,
)
from trademind.services.learning.pairs import (
    PairConfig,
    align_pair_bars,
    compute_pair_stats,
    format_pairs_report,
    run_pairs_backtest,
    simulate_pair,
    summarize_pairs,
)
from trademind.services.market_data.source import DataSource
from trademind.services.strategy_engine.swing import (
    AccumDistBreakout,
    CupHandle,
    RallyBaseRally,
    SupertrendTrend,
    build_swing_instances,
)
from trademind.services.strategy_engine.swing.base import available_swing
from trademind.services.strategy_engine.swing.indicators import (
    CausalSwingTracker,
    ad_line,
    atr,
    cmf,
    ema,
    supertrend,
)
from trademind.services.swing.features import DailyHistory
from trademind.services.swing.scanner import format_scan_report, scan_daily_opportunities
from trademind.shared.config import load_config
from trademind.shared.enums import ExitReason, Segment, Side
from trademind.shared.exceptions import HoldoutAccessError


def _make_bars(closes: list[float], opens: list[float] | None = None,
               highs: list[float] | None = None, lows: list[float] | None = None,
               volumes: list[float] | None = None, start: date = date(2023, 1, 2)) -> pd.DataFrame:
    n = len(closes)
    dates = pd.bdate_range(start=start, periods=n)
    c = np.asarray(closes, dtype=float)
    o = np.asarray(opens if opens is not None else c * 0.995, dtype=float)
    h = np.asarray(highs if highs is not None else np.maximum(o, c) * 1.008, dtype=float)
    lo = np.asarray(lows if lows is not None else np.minimum(o, c) * 0.992, dtype=float)
    v = np.asarray(volumes if volumes is not None else np.full(n, 100_000.0), dtype=float)
    return pd.DataFrame({
        "ts": pd.DatetimeIndex(dates).tz_localize("Asia/Kolkata"),
        "open": o,
        "high": h,
        "low": lo,
        "close": c,
        "volume": v,
    })


class _MemDailySource(DataSource):
    def __init__(self, bars_by_sym: dict[str, pd.DataFrame]) -> None:
        self._data = bars_by_sym

    def get_bars(self, symbol: str, interval: str, start: date, end: date) -> pd.DataFrame:
        df = self._data.get(symbol)
        if df is None or df.empty:
            return pd.DataFrame()
        d = pd.to_datetime(df["ts"]).dt.date
        return df[(d >= start) & (d <= end)].reset_index(drop=True)


# ---- Causal Indicators & Tracker ------------------------------------------------------------------


def test_indicators_strictly_causal_and_tracker_matches_array_outputs() -> None:
    rng = np.random.default_rng(42)
    n = 300
    c = 100.0 + np.cumsum(rng.normal(0.15, 1.4, n))
    c = np.maximum(c, 20.0)
    o = c * (1.0 - rng.uniform(-0.005, 0.005, n))
    h = np.maximum(o, c) * (1.0 + rng.uniform(0.002, 0.02, n))
    lo = np.minimum(o, c) * (1.0 - rng.uniform(0.002, 0.02, n))
    v = rng.uniform(50_000, 300_000, n)

    bars1 = _make_bars(c.tolist(), o.tolist(), h.tolist(), lo.tolist(), v.tolist())
    bars2 = bars1.copy()
    cutoff = 240
    bars2.loc[cutoff + 1 :, "close"] = 9999.0
    bars2.loc[cutoff + 1 :, "high"] = 10500.0
    bars2.loc[cutoff + 1 :, "low"] = 10.0
    bars2.loc[cutoff + 1 :, "volume"] = 1e9

    e1 = ema(bars1["close"].to_numpy(), 20)[: cutoff + 1]
    e2 = ema(bars2["close"].to_numpy()[: cutoff + 1], 20)
    assert np.allclose(e1, e2, equal_nan=True, atol=1e-12)

    a1 = atr(bars1["high"].to_numpy(), bars1["low"].to_numpy(), bars1["close"].to_numpy(), 14)[: cutoff + 1]
    a2 = atr(
        bars2["high"].to_numpy()[: cutoff + 1],
        bars2["low"].to_numpy()[: cutoff + 1],
        bars2["close"].to_numpy()[: cutoff + 1],
        14,
    )
    assert np.allclose(a1, a2, equal_nan=True, atol=1e-12)

    st_l1, st_d1 = supertrend(
        bars1["high"].to_numpy(), bars1["low"].to_numpy(), bars1["close"].to_numpy(), 10, 3.0
    )
    st_l2, st_d2 = supertrend(
        bars2["high"].to_numpy()[: cutoff + 1],
        bars2["low"].to_numpy()[: cutoff + 1],
        bars2["close"].to_numpy()[: cutoff + 1],
        10,
        3.0,
    )
    assert np.allclose(st_l1[: cutoff + 1], st_l2, equal_nan=True, atol=1e-12)
    assert np.array_equal(st_d1[: cutoff + 1], st_d2)

    cmf1 = cmf(h, lo, c, v, 20)[: cutoff + 1]
    cmf2 = cmf(h[: cutoff + 1], lo[: cutoff + 1], c[: cutoff + 1], v[: cutoff + 1], 20)
    assert np.allclose(cmf1, cmf2, equal_nan=True, atol=1e-12)

    ad1 = ad_line(h, lo, c, v)[: cutoff + 1]
    ad2 = ad_line(h[: cutoff + 1], lo[: cutoff + 1], c[: cutoff + 1], v[: cutoff + 1])
    assert np.allclose(ad1, ad2, atol=1e-9)

    # Incremental tracker equivalence
    hist = DailyHistory("TEST", bars1)
    tracker = CausalSwingTracker(st_period=10, st_mult=3.0, ema_fast=20, ema_slow=50)
    e50_full = ema(c, 50)
    for t in range(len(bars1)):
        snap = tracker.update(hist.view(t))
        if t >= 60:
            assert snap.ema20 == pytest.approx(e1[t] if t <= cutoff else ema(c, 20)[t], abs=1e-11)
            assert snap.ema50 == pytest.approx(e50_full[t], abs=1e-11)
            assert snap.atr14 == pytest.approx(atr(h, lo, c, 14)[t], abs=1e-11)
            assert snap.st_line == pytest.approx(st_l1[t], abs=1e-11)
            assert snap.st_dir == int(st_d1[t])
            assert snap.ad_val == pytest.approx(ad_line(h, lo, c, v)[t], rel=1e-9)


# ---- Registry & Config Integration ----------------------------------------------------------------


def test_registry_and_config_include_all_varsity_swing_strategies() -> None:
    cfg = load_config(Path("config"))
    reg = set(available_swing())
    assert {"swing_vcp", "accum_dist_breakout", "supertrend_trend", "cup_handle", "rally_base_rally"} <= reg
    built = build_swing_instances(cfg.strategies.swing)
    ids = {s.id for s in built}
    assert ids == {"accum_dist_breakout", "supertrend_trend", "rally_base_rally"}


# ---- accum_dist_breakout --------------------------------------------------------------------------


def _stage2_with_base(n_uptrend: int = 230, base_len: int = 35, distribution: bool = False) -> pd.DataFrame:
    # Smooth rising Stage-2 uptrend followed by a tight accumulation/distribution consolidation box
    closes = [100.0 + 0.45 * i for i in range(n_uptrend)]
    opens = [c - 0.3 for c in closes]
    highs = [c + 0.6 for c in closes]
    lows = [c - 0.8 for c in closes]
    vols = [100_000.0 for _ in closes]

    base_top = closes[-1]
    for k in range(base_len):
        c = base_top - 2.0 + 0.05 * ((k % 5) - 2)
        if distribution:
            # Weak closes near bar low on elevated volume -> negative CMF
            lo = c - 0.1
            hi = c + 3.0
            o = c + 1.5
            v = 180_000.0
        else:
            # Strong closes near bar high on steady volume -> positive CMF & rising A/D line
            lo = c - 3.0
            hi = c + 0.2
            o = c - 1.2
            v = 140_000.0
        closes.append(c)
        opens.append(o)
        highs.append(hi)
        lows.append(lo)
        vols.append(v)

    # Breakout candle above base highs (~base_top + 0.2)
    bo_c = base_top + 3.5
    closes.append(bo_c)
    opens.append(base_top - 0.2)
    highs.append(bo_c + 0.4)
    lows.append(base_top - 0.5)
    vols.append(260_000.0 if not distribution else 260_000.0)
    return _make_bars(closes, opens, highs, lows, vols)


def test_accum_dist_breakout_fires_on_accumulation_rejects_distribution_and_trails_supertrend() -> None:
    acc_bars = _stage2_with_base(distribution=False)
    dist_bars = _stage2_with_base(distribution=True)

    strat = AccumDistBreakout()
    acc_hist = DailyHistory("ACC", acc_bars)
    for t in range(acc_hist.dates.shape[0] - 1):
        assert strat.on_close(acc_hist.view(t)) is None
    sig = strat.on_close(acc_hist.view(acc_hist.dates.shape[0] - 1))
    assert sig is not None
    assert sig.side == Side.LONG and sig.target is None
    assert sig.features["cmf"] >= strat.params.min_cmf

    strat_dist = AccumDistBreakout()
    dist_hist = DailyHistory("DIST", dist_bars)
    for t in range(dist_hist.dates.shape[0] - 1):
        strat_dist.on_close(dist_hist.view(t))
    assert strat_dist.on_close(dist_hist.view(dist_hist.dates.shape[0] - 1)) is None

    # Trailing Supertrend exit: never fires on held_days==1, stays open in uptrend, exits on sharp crash
    crash_df = acc_bars.copy()
    last_close = float(crash_df["close"].iloc[-1])
    extra_rows = []
    for k in range(1, 15):
        px = last_close + k * 2.0 if k <= 5 else last_close - (k - 5) * 8.0
        extra_rows.append({
            "ts": crash_df["ts"].iloc[-1] + timedelta(days=k),
            "open": px + 0.5,
            "high": px + 1.5,
            "low": px - 1.5,
            "close": px,
            "volume": 200_000.0,
        })
    ext_hist = DailyHistory("EXT", pd.concat([crash_df, pd.DataFrame(extra_rows)], ignore_index=True))
    strat_trail = AccumDistBreakout()
    start_idx = len(acc_bars) - 1
    assert strat_trail.exit_mark(ext_hist.view(start_idx), 1) is None
    exited_at = None
    for step in range(1, 15):
        res = strat_trail.exit_mark(ext_hist.view(start_idx + step), step + 1)
        if res == ExitReason.RULE:
            exited_at = step
            break
    assert exited_at is not None and exited_at > 5


# ---- cup_handle, rally_base_rally & supertrend_trend -----------------------------------------------


def test_cup_handle_fires_on_u_cup_and_upper_handle_breakout() -> None:
    # 210-bar Stage-2 advance -> 50-bar smooth U-cup (depth ~18%) -> 10-bar tight upper handle -> breakout
    pre = [100.0 + 0.5 * i for i in range(210)]
    rim = pre[-1]
    # Cup: 16 bars down to ~82% rim, 18 bars rounded bottom, 16 bars recovery back near rim
    left = [rim * (1.0 - 0.18 * (k / 15.0)) for k in range(16)]
    mid_base = left[-1]
    bottom = [mid_base + 1.5 * math.sin(k / 17.0 * math.pi) for k in range(18)]
    right = [mid_base + (rim - mid_base) * (k / 15.0) for k in range(16)]
    cup = left + bottom + right
    # Handle: 10 bars shallow upper-half drift (~4% deep) on quiet volume
    handle = [rim * (0.99 - 0.003 * k) for k in range(10)]
    bo = rim * 1.02
    all_c = pre + cup + handle + [bo]
    opens = [c * 0.996 for c in all_c[:-1]] + [handle[-1]]
    highs = [max(o, c) * 1.005 for o, c in zip(opens, all_c, strict=True)]
    lows = [min(o, c) * 0.995 for o, c in zip(opens, all_c, strict=True)]
    vols = [100_000.0] * (len(pre) + len(cup)) + [60_000.0] * len(handle) + [200_000.0]
    df = _make_bars(all_c, opens, highs, lows, vols)
    hist = DailyHistory("CUP", df)
    strat = CupHandle()
    for t in range(len(df) - 1):
        strat.on_close(hist.view(t))
    sig = strat.on_close(hist.view(len(df) - 1))
    assert sig is not None and sig.target is None
    assert 10.0 <= sig.features["cup_depth_pct"] <= 35.0
    assert sig.features["handle_depth_pct"] <= 12.0


def test_rally_base_rally_fires_on_impulse_tight_base_breakout() -> None:
    # 245-bar Stage-2 advance -> 6-bar strong leg-in rally (+12%) -> 5-bar tight upper pause (<3%) -> breakout
    pre = [100.0 + 0.45 * i for i in range(245)]
    base_px = pre[-1]
    rally = [base_px * (1.0 + 0.02 * (k + 1)) for k in range(6)]
    pause_lvl = rally[-1]
    base = [pause_lvl * (0.995 + 0.003 * ((k % 3) - 1)) for k in range(5)]
    bo = pause_lvl * 1.025
    all_c = pre + rally + base + [bo]
    opens = [c * 0.996 for c in all_c[:-1]] + [pause_lvl * 0.998]
    highs = [max(o, c) * 1.004 for o, c in zip(opens, all_c, strict=True)]
    lows = [min(o, c) * 0.996 for o, c in zip(opens, all_c, strict=True)]
    vols = [100_000.0] * len(pre) + [160_000.0] * len(rally) + [75_000.0] * len(base) + [210_000.0]
    df = _make_bars(all_c, opens, highs, lows, vols)
    hist = DailyHistory("RBR", df)
    strat = RallyBaseRally()
    for t in range(len(df) - 1):
        strat.on_close(hist.view(t))
    sig = strat.on_close(hist.view(len(df) - 1))
    assert sig is not None and sig.target is None
    assert sig.features["rally_gain_pct"] >= 7.0
    assert sig.features["base_range_pct"] <= 8.0


def test_supertrend_trend_fires_only_on_bullish_flip_in_aligned_uptrend() -> None:
    # Rising Stage-2 curve (>=252 bars for high_252) -> pullback flipping bearish -> crisp flip
    closes = [100.0 + 0.6 * i for i in range(255)]
    peak = closes[-1]
    pullback = [peak - 1.8 * k for k in range(1, 10)]
    rebound = pullback[-1] + 10.5
    all_c = closes + pullback + [rebound]
    opens = [c - 0.2 for c in all_c[:-1]] + [pullback[-1] + 1.0]
    highs = [max(o, c) + 0.6 for o, c in zip(opens, all_c, strict=True)]
    lows = [min(o, c) - 0.6 for o, c in zip(opens, all_c, strict=True)]
    vols = [100_000.0] * (len(all_c) - 1) + [180_000.0]

    df = _make_bars(all_c, opens, highs, lows, vols)
    hist = DailyHistory("ST1", df)
    strat = SupertrendTrend()
    fired_at = []
    for t in range(len(df)):
        if strat.on_close(hist.view(t)) is not None:
            fired_at.append(t)
    assert len(df) - 1 in fired_at
    assert strat.exit_mark(hist.view(len(df) - 1), 2) is None


# ---- Statistical Pair Trading (Varsity Module 10) -------------------------------------------------


def test_pair_trading_mean_reversion_stop_and_holdout_guard() -> None:
    rng = np.random.default_rng(7)
    n = 150
    b_close = 1000.0 + np.cumsum(rng.normal(0.3, 6.0, n))
    noise = rng.normal(0.0, 12.0, n)
    # Keep days 0..94 tight (< 1.5 sigma) so no random pre-trigger occurs, then inject -2.5 sigma -> 0
    noise[:95] = np.clip(noise[:95], -14.0, 14.0)
    noise[95:98] = -28.0
    noise[98:102] = -14.0
    noise[102:108] = 1.0
    a_close = 200.0 + 1.5 * b_close + noise

    ba = _make_bars(
        a_close.tolist(),
        opens=a_close.tolist(),
        highs=(a_close + 2).tolist(),
        lows=(a_close - 2).tolist(),
        start=date(2024, 1, 1),
    )
    bb = _make_bars(
        b_close.tolist(),
        opens=b_close.tolist(),
        highs=(b_close + 2).tolist(),
        lows=(b_close - 2).tolist(),
        start=date(2024, 1, 1),
    )
    aligned = align_pair_bars(ba, bb)
    cfg = load_config(Path("config"))
    pcfg = PairConfig(
        lookback=60,
        z_entry=2.0,
        z_exit=0.0,
        z_stop=3.5,
        min_corr=0.40,
        min_sigma_pct=0.004,
        segment=Segment.FUT,
    )
    trades = simulate_pair(
        "SYMA", "SYMB", "Test", aligned, date(2024, 4, 1), date(2024, 7, 30), cfg.costs, pcfg
    )
    assert len(trades) >= 1
    reverted = [t for t in trades if t.exit_reason == "MEAN_REVERT"]
    assert len(reverted) >= 1
    assert reverted[0].net_pnl > 0.0
    assert reverted[0].costs > 0.0

    # Holdout access guard must reject research dates touching holdout_start
    src = _MemDailySource({"HDFCBANK": ba, "KOTAKBANK": bb})
    with pytest.raises(HoldoutAccessError):
        run_pairs_backtest(
            cfg,
            src,
            date(2026, 4, 1),
            cfg.settings.validation.holdout_start,
            data_split="research",
            pairs=(("HDFCBANK", "KOTAKBANK", "Bank"),),
        )

    # Check report & stats helpers
    summary = summarize_pairs(trades)
    assert summary["trades"] == len(trades)
    assert "Pair Trading:" in format_pairs_report(trades)
    assert compute_pair_stats(a_close[:60], b_close[:60]) is not None


def test_cli_pairs_and_strategies_smoke() -> None:
    runner = CliRunner()
    res_strat = runner.invoke(app, ["strategies"])
    assert res_strat.exit_code == 0
    assert "accum_dist_breakout" in res_strat.stdout
    assert "cup_handle" in res_strat.stdout
    assert "rally_base_rally" in res_strat.stdout
    assert "supertrend_trend" in res_strat.stdout

    res_pairs = runner.invoke(app, ["pairs", "--help"])
    assert res_pairs.exit_code == 0
    assert "Varsity Module 10" in res_pairs.stdout


def test_uncap_trade_limits_lifts_intraday_and_swing_caps() -> None:
    from trademind.cli import _uncap_trade_limits

    cfg = load_config(Path("config"))
    uncapped = _uncap_trade_limits(cfg)
    assert uncapped.settings.risk.max_trades_per_day == 10_000
    assert uncapped.settings.risk.max_open_positions == 10_000
    assert uncapped.settings.risk.max_consecutive_losses == 10_000
    assert uncapped.settings.swing is not None
    assert uncapped.settings.swing.risk.max_trades_per_day == 10_000
    assert uncapped.settings.swing.risk.as_risk_config().max_open_positions == 10_000


def test_eod_scanner_detects_swing_setup_and_formats_report() -> None:
    acc = _stage2_with_base(distribution=False)
    reg = _make_bars([20_000.0 + 10.0 * i for i in range(len(acc))])
    src = _MemDailySource({"NIFTY 50": reg, "RELIANCE": acc})
    cfg = load_config(Path("config"))
    rep = scan_daily_opportunities(cfg, src, acc["ts"].iloc[-1].date())
    assert rep.regime == "BULL"
    assert rep.symbols_scanned >= 1
    assert any(h.strategy == "accum_dist_breakout@day" and h.symbol == "RELIANCE" for h in rep.swing_hits)
    assert "EOD Scan (" in format_scan_report(rep)

    res_scan = CliRunner().invoke(app, ["scan", "--help"])
    assert res_scan.exit_code == 0
    assert "Varsity swing strategies" in res_scan.stdout


def test_varsity_options_buying_and_debit_spread_on_synthetic_chain() -> None:
    # Underlying rally -> pullback flipping Supertrend bearish -> crisp bullish flip -> sustained rally
    closes = [20_000.0 + 30.0 * i for i in range(60)]
    peak = closes[-1]
    pullback = [peak - 90.0 * k for k in range(1, 7)]
    flip_and_rally = [pullback[-1] + 550.0 + 80.0 * k for k in range(6)]
    all_c = closes + pullback + flip_and_rally
    opens = [c - 10.0 for c in all_c]
    highs = [max(o, c) + 40.0 for o, c in zip(opens, all_c, strict=True)]
    lows = [min(o, c) - 40.0 for o, c in zip(opens, all_c, strict=True)]
    bars = _make_bars(all_c, opens, highs, lows, start=date(2024, 1, 1))
    days = [t.date() for t in bars["ts"]]
    exp = days[-1] + timedelta(days=14)

    # Synthetic option quotes tracking intrinsic + decreasing time value as underlying rallies
    opt_rows = []
    for i, d in enumerate(days):
        spot = all_c[i]
        for k in (21_200.0, 21_500.0, 21_800.0, 22_100.0):
            for opt_type in ("CE", "PE"):
                intrinsic = max(0.0, spot - k) if opt_type == "CE" else max(0.0, k - spot)
                px = intrinsic + 120.0 * max(0.2, 1.0 - i / 120.0)
                opt_rows.append({
                    "date": d.isoformat(),
                    "symbol": "NIFTY",
                    "expiry": exp.isoformat(),
                    "strike": k,
                    "opt": opt_type,
                    "open": px,
                    "high": px + 10.0,
                    "low": max(0.05, px - 10.0),
                    "close": px + 5.0,
                    "volume": 50_000.0,
                    "oi": 100_000.0,
                    "fut_close": spot,
                })
    opts_df = pd.DataFrame(opt_rows)
    cfg = load_config(Path("config"))
    src = _MemDailySource({"NIFTY 50": bars})

    for strat_name in ("long_option_trend", "debit_spread_trend"):
        trades = run_options_backtest(
            cfg,
            src,
            opts_df,
            days[45],
            days[-1],
            data_split="research",
            opt_cfg=OptionBacktestConfig(strategy=strat_name, min_dte=5, max_dte=40),
            symbols=("NIFTY",),
        )
        assert len(trades) >= 1
        assert trades[0].net_pnl > 0.0
        assert trades[0].costs > 0.0
        assert strat_name in format_options_report(trades, label=strat_name)

    with pytest.raises(HoldoutAccessError):
        run_options_backtest(
            cfg,
            src,
            opts_df,
            date(2026, 4, 15),
            cfg.settings.validation.holdout_start,
            data_split="research",
            symbols=("NIFTY",),
        )

    res_opt = CliRunner().invoke(app, ["options", "varsity", "--help"])
    assert res_opt.exit_code == 0
    assert "Varsity Module 5 & 6" in res_opt.stdout


def test_supertrend_profit_lock_orb_stock_only_and_pairs_wf_filter() -> None:
    from trademind.services.learning.pairs import PairTrade, _filter_walkforward_trades
    from trademind.services.strategy_engine.equity.orb_momentum import OrbMomentum

    assert SupertrendTrend.version == "2" and SupertrendTrend.block_bear_regime is True
    assert OrbMomentum("5minute", {"allow_indices": False}).params.allow_indices is False

    # Profit lock test: steady uptrend past +3R then a sharp pullback > 1.5*ATR14 triggers ExitReason.RULE
    closes = [100.0 + 0.6 * i for i in range(255)]
    peak = closes[-1]
    pullback = [peak - 1.8 * k for k in range(1, 10)]
    rebound = pullback[-1] + 10.5
    rally = [rebound + 5.0 * k for k in range(1, 8)]
    sharp_dip = [rally[-1] - 16.0]  # reversal > 1.5*ATR14 triggers profit lock
    df = _make_bars(
        closes + pullback + [rebound] + rally + sharp_dip,
        volumes=[100_000.0] * 264 + [180_000.0] + [120_000.0] * 8,
    )
    hist = DailyHistory("LOCK", df)
    strat = SupertrendTrend()
    flip_idx = len(closes) + len(pullback)
    for t in range(flip_idx + 1):
        strat.on_close(hist.view(t))
    strat._pending_stop["LOCK"] = float(df["close"].iloc[flip_idx]) - 5.0
    assert strat.exit_mark(hist.view(flip_idx + 1), 1) is None
    for held, idx in enumerate(range(flip_idx + 2, len(df) - 1), start=2):
        strat.exit_mark(hist.view(idx), held)
    assert strat.exit_mark(hist.view(len(df) - 1), len(rally) + 2) == ExitReason.RULE

    # Walk-forward pair filter keeps winning pair and blocks chronic loser after min_history=3
    def _pt(pair: str, d: date, pnl: float) -> PairTrade:
        return PairTrade(pair, "S", "A", "B", "LONG_SPREAD", d, d + timedelta(days=1), 1,
                         -2.2, 0.0, 0.7, 1.0, 10, 10, 100.0, 101.0, 100.0, 100.0,
                         "MEAN_REVERT", pnl, 10.0, pnl, pnl / 500.0)

    sample = [
        _pt("LOSER/PAIR", date(2024, 1, 2), -1000.0),
        _pt("LOSER/PAIR", date(2024, 1, 10), -1000.0),
        _pt("LOSER/PAIR", date(2024, 1, 20), -1000.0),
        _pt("LOSER/PAIR", date(2024, 2, 1), +500.0),  # blocked by prior 3 losses
        _pt("WINNER/PAIR", date(2024, 1, 2), +1000.0),
        _pt("WINNER/PAIR", date(2024, 1, 10), +1000.0),
        _pt("WINNER/PAIR", date(2024, 1, 20), +1000.0),
        _pt("WINNER/PAIR", date(2024, 2, 1), +500.0),  # kept
    ]
    kept = _filter_walkforward_trades(sample, min_history=3, window=6)
    assert [t.pair for t in kept].count("LOSER/PAIR") == 3
    assert [t.pair for t in kept].count("WINNER/PAIR") == 4
