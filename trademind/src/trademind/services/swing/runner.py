"""Swing backtest runner: load daily bars, simulate, journal, ledger (T18, PLAN 5.2a, 9.2)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, timedelta

import numpy as np

from trademind.database.journal import Journal, params_hash
from trademind.services.backtesting.runner import check_split
from trademind.services.learning.ledger import Hypothesis, ResearchLedger, ledger_dir
from trademind.services.market_data.source import DataSource
from trademind.services.risk_engine.engine import RiskEngine
from trademind.services.strategy_engine.swing.base import SwingStrategy, build_swing_instances
from trademind.services.swing.engine import SwingSimulator
from trademind.services.swing.features import DailyHistory
from trademind.services.swing.universe import Universe, load_universe
from trademind.shared.config import AppConfig, config_hash
from trademind.shared.exceptions import ConfigError, DataError

log = logging.getLogger(__name__)


def load_histories(cfg: AppConfig, source: DataSource, symbols: list[str], start: date, end: date
                   ) -> dict[str, DailyHistory]:
    sw = cfg.settings.swing
    load_start = start - timedelta(days=sw.warmup_days)
    out: dict[str, DailyHistory] = {}
    for sym in symbols:
        bars = source.get_bars(sym, sw.interval, load_start, end)
        if bars.empty:
            log.warning("no daily bars", extra={"symbol": sym})
            continue
        out[sym] = DailyHistory(sym, bars)
    return out


def run_swing_backtest(
    cfg: AppConfig,
    source: DataSource,
    start: date,
    end: date,
    journal: Journal,
    *,
    data_split: str = "research",
    only: set[str] | None = None,
    strategies: list[SwingStrategy] | None = None,
    source_name: str = "unknown",
    progress: Callable[[date, int, int], None] | None = None,
    universe: Universe | None = None,
) -> str:
    """Returns the run id. The source must serve unadjusted-on-read daily bars: Kite's day candles
    are already adjusted, so corporate actions are never applied to them again (D34)."""
    check_split(cfg, start, end, data_split)
    sw = cfg.settings.swing
    if sw is None:
        raise ConfigError("settings.yaml has no swing block")
    instances = strategies if strategies is not None else build_swing_instances(cfg.strategies.swing, only)
    if not instances:
        raise ConfigError("no enabled swing instances")
    universe = universe or load_universe(cfg)
    regime_sym = sw.regime_symbol
    histories = load_histories(cfg, source, sorted({*universe.data_symbols(), regime_sym}), start, end)
    regime = histories.pop(regime_sym, None) if regime_sym not in universe.data_symbols() \
        else histories.get(regime_sym)
    if regime is None:
        raise DataError(f"no daily data for the regime symbol {regime_sym}; download it first")
    sessions = [d for d in regime.dates if start <= d <= end]
    if not sessions:
        raise DataError("no sessions in the requested range")

    run_id = journal.start_run(
        mode="backtest", data_split=data_split, period_start=start, period_end=end,
        config_hash=config_hash(cfg.config_dir), source=source_name,
        instances=[x.instance_id for x in instances],
    )
    sim = SwingSimulator(instances, histories, universe, RiskEngine(sw.risk.as_risk_config()), cfg.costs,
                         run_id, regime)
    try:
        for k, day in enumerate(sessions):
            sim.step(day)
            if progress:
                progress(day, k + 1, len(sessions))
        res = sim.finish(sessions[-1])
        journal.log_signals(res.signals)
        journal.log_trades(res.trades)
        ledger = ResearchLedger(ledger_dir(cfg))
        for x in instances:
            r = [t.r_multiple for t in res.trades if t.instance_id == x.instance_id]
            params = x.params.model_dump(mode="json")
            if data_split == "research":
                ledger.record_hypothesis(
                    Hypothesis(x.id, x.version, "day", params_hash(params), universe.id),
                    run_id=run_id, period_start=start, period_end=end, source=source_name,
                )
            journal.log_trial(run_id=run_id, strategy_id=x.id, strategy_version=x.version, timeframe="day",
                              params=params, data_split=data_split, period_start=start, period_end=end,
                              n_trades=len(r), expectancy_r=float(np.mean(r)) if r else None)
        journal.finish_run(run_id, status="done", n_signals=len(res.signals), n_trades=len(res.trades),
                           sessions=sessions)
    except Exception:
        journal.finish_run(run_id, status="failed", n_signals=0, n_trades=0)
        raise
    return run_id
