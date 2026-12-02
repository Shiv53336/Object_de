"""The T24 event table: every detector event on the point-in-time universe, with features and the
simulated trade's result after costs as labels.

Events run through the normal engine (`EngineSession`, `PaperBroker`) with an **events risk
profile**: the daily, open-position and loss limits are set out of reach, so every event becomes a
trade unless the same instance already holds that symbol (`position_exists`). Each session uses
only the stocks that were index members that day. Nothing here is judged: no journal run, no
ledger line (D36).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

from trademind.services.backtesting.dataset import SymbolData, prepare_symbol
from trademind.services.backtesting.runner import check_split
from trademind.services.backtesting.session import EngineSession
from trademind.services.events.data import MARGIN_DAYS
from trademind.services.events.features import cum_volume_rvol, daily_features, event_features
from trademind.services.instrument_registry.registry import build_instruments
from trademind.services.market_data.source import DataSource
from trademind.services.paper_broker.broker import PaperBroker
from trademind.services.risk_engine.engine import RiskEngine
from trademind.services.strategy_engine.base import Strategy
from trademind.services.swing.universe import Universe
from trademind.shared.clock import IST
from trademind.shared.config import AppConfig, RiskConfig
from trademind.shared.enums import Segment
from trademind.shared.exceptions import DataError
from trademind.shared.models import Instrument, Trade

KEYS = ("event_id", "symbol", "ts", "detector", "timeframe", "side")
LABELS = ("net_r", "gross_r", "cost_r", "exit_reason", "mfe_r", "mae_r", "minutes_held", "win")
DAILY_LOOKBACK_DAYS = 120  # calendar days of day candles before a chunk: 50 sessions for sma50


def events_risk(cfg: AppConfig) -> RiskConfig:
    """Normal sizing (1R, notional cap); every limit that could drop an event set out of reach."""
    r = cfg.settings.risk
    return RiskConfig(
        risk_per_trade_inr=r.risk_per_trade_inr,
        max_notional_inr=r.max_notional_inr,
        max_trades_per_day=10**9,
        max_open_positions=10**9,
        max_consecutive_losses=10**9,
        daily_loss_limit_r=-1e18,
        kill_switch=False,
    )


def stock_instrument(symbol: str) -> Instrument:
    return Instrument(symbol, "NSE", "stock", Segment.EQ_INTRADAY, 1, 0.05, True)


def day_candles_frame(day: pd.DataFrame) -> pd.DataFrame | None:
    """Stored day candles in `build_daily`'s shape (indexed by session date)."""
    if day.empty:
        return None
    out = day.assign(day=day["ts"].dt.tz_convert(IST).dt.date).set_index("day")
    return out[["open", "high", "low", "close", "volume"]]


@dataclass
class BuildReport:
    sessions: int = 0
    symbols: int = 0
    no_minute_data: list[str] = field(default_factory=list)
    no_day_data: list[str] = field(default_factory=list)
    member_days: int = 0
    member_days_without_data: int = 0


def labels(t: Trade) -> dict:
    risk = t.risk_per_unit * t.qty
    return {
        "net_r": t.r_multiple,
        "gross_r": t.gross_pnl / risk,
        "cost_r": t.costs / risk,
        "exit_reason": str(t.exit_reason),
        "mfe_r": t.mfe_r,
        "mae_r": t.mae_r,
        "minutes_held": (t.exit_ts - t.entry_ts) / pd.Timedelta(minutes=1),
        "win": bool(t.r_multiple > 0),
    }


def build_events(
    cfg: AppConfig,
    source: DataSource,
    universe: Universe,
    start: date,
    end: date,
    detectors: list[Strategy],
    *,
    day_source: DataSource | None = None,
    progress: Callable[[date, int, int], None] | None = None,
) -> tuple[pd.DataFrame, BuildReport]:
    """One row per event from `start` to `end`. Refuses holdout dates like any research run."""
    check_split(cfg, start, end, "research")
    s = cfg.settings
    rep = BuildReport()
    timeframes = {d.minutes for d in detectors}
    load_start = start - timedelta(days=MARGIN_DAYS)
    wanted = sorted({st.kite_symbol for st in universe.stints if st.kite_symbol and st.start <= end
                     and (st.end is None or st.end >= start)})
    market_inst = build_instruments(s)[s.market_symbol]

    data: dict[str, SymbolData] = {}
    extra: dict[str, tuple[pd.DataFrame | None, pd.DataFrame]] = {}
    for sym in [s.market_symbol, *wanted]:
        inst = market_inst if sym == s.market_symbol else stock_instrument(sym)
        raw = source.get_bars(sym, s.session.base_interval, load_start, end)
        if raw.empty:
            rep.no_minute_data.append(sym)
            continue
        daily = None
        if day_source is not None:
            daily = day_candles_frame(day_source.get_bars(
                sym, "day", start - timedelta(days=DAILY_LOOKBACK_DAYS + MARGIN_DAYS), end))
            if daily is None:
                rep.no_day_data.append(sym)
        sd = prepare_symbol(inst, raw, cfg, timeframes, daily=daily)
        data[sym] = sd
        if sym != s.market_symbol:
            dfeat = daily_features(daily if daily is not None else _daily_from(sd))
            extra[sym] = (dfeat, cum_volume_rvol(sd.base, (s.session.open.hour, s.session.open.minute)))
    if s.market_symbol not in data:
        raise DataError(f"no data for market symbol {s.market_symbol}")
    sessions = [d for d in sorted(data[s.market_symbol].base_slices) if start <= d <= end]
    if not sessions:
        raise DataError("no sessions in the requested range")
    rep.sessions = len(sessions)
    rep.symbols = len(data) - 1

    run_id = f"events-{uuid.uuid4().hex[:12]}"
    broker = PaperBroker(cfg.costs, s.session, run_id)
    engine = EngineSession(cfg, detectors, broker, RiskEngine(events_risk(cfg)), run_id)
    rows: list[dict] = []
    for k, day in enumerate(sessions):
        members = universe.tradable_on(day)
        rep.member_days += len(members)
        frames, opening, eod = {}, {}, {}
        for sym in sorted(members | {s.market_symbol}):
            sd = data.get(sym)
            fr = sd.frames(day, cfg) if sd is not None else None
            if fr is None:
                rep.member_days_without_data += int(sym != s.market_symbol)
                continue
            frames[sym], opening[sym], eod[sym] = fr, sd.opening(day), sd.eod_tags(day)
        res = engine.run_day(day, frames, opening, eod)
        rows += _day_rows(res.signals, res.trades, frames, opening, extra, s.market_symbol, universe.id)
        if progress:
            progress(day, k + 1, len(sessions))
    return _table(rows), rep


def _daily_from(sd: SymbolData) -> pd.DataFrame:
    from trademind.services.market_data.resample import build_daily
    return build_daily(sd.base)


def _ranks(opening: dict[str, dict], frames: dict) -> dict[str, int]:
    """1 = highest opening-range relative volume among today's member stocks."""
    vals = {sym: op.get("or_rvol") for sym, op in opening.items()
            if frames[sym].instrument.kind == "stock" and op.get("or_rvol") is not None}
    order = sorted(vals, key=lambda x: (-vals[x], x))
    return {sym: i + 1 for i, sym in enumerate(order)}


def _day_rows(signals: list[dict], trades: list[Trade], frames: dict, opening: dict,
              extra: dict, market_symbol: str, universe_id: str) -> list[dict]:
    by_sid = {t.signal_id: t for t in trades}
    ranks = _ranks(opening, frames)
    market = frames.get(market_symbol)
    seen: dict[str, list[pd.Timestamp]] = {}
    out = []
    for rec in sorted(signals, key=lambda r: (r["ts"] + pd.Timedelta(minutes=int(r["timeframe"][:-6])),
                                              r["symbol"], r["instance_id"], r["side"])):
        sym = rec["symbol"]
        decided = rec["ts"] + pd.Timedelta(minutes=int(rec["timeframe"].removesuffix("minute")))
        before = sum(1 for x in seen.get(sym, []) if x < decided)
        seen.setdefault(sym, []).append(decided)
        fr = frames[sym]
        dfeat, cvr = extra[sym]
        drow = dfeat.loc[fr.ctx.day] if fr.ctx.day in dfeat.index else None
        feats = event_features(rec, fr, market, drow, cvr, ranks.get(sym), before)
        t = by_sid.get(rec["signal_id"])
        row = {
            "event_id": f"{sym}|{rec['ts'].isoformat()}|{rec['instance_id']}|{rec['side']}",
            "symbol": sym,
            "ts": rec["ts"],
            "detector": rec["strategy_id"],
            "timeframe": rec["timeframe"],
            "side": rec["side"],
            "detector_version": rec["strategy_version"],
            "stop": rec["stop"],
            "target": rec["target"],
            "approved": bool(rec["approved"]) and t is not None,
            "reject_reason": rec["reject_reason"],
            "universe_id": universe_id,
            **{f"f_{k}": v for k, v in feats.items()},
        }
        row.update(labels(t) if t is not None else dict.fromkeys(LABELS))
        out.append(row)
    return out


def _table(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=[*KEYS, *LABELS])
    df = pd.DataFrame(rows)
    for c in df.columns:
        if df[c].dtype == object:
            vals = df[c].dropna()
            if len(vals) and vals.map(lambda v: isinstance(v, (bool, np.bool_))).all():
                df[c] = df[c].astype("boolean")
            elif len(vals) and vals.map(lambda v: isinstance(v, (int, float))).all():
                df[c] = pd.to_numeric(df[c], errors="coerce")
            elif len(vals):
                df[c] = df[c].astype("string")
    return df.sort_values(["ts", "symbol", "detector", "timeframe", "side"]).reset_index(drop=True)
