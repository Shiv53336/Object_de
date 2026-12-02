"""Daily EOD scanner for Varsity swing strategies and statistical sector pairs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from trademind.services.learning.pairs import (
    DEFAULT_SECTOR_PAIRS,
    PairConfig,
    align_pair_bars,
    compute_pair_stats,
)
from trademind.services.market_data.source import DataSource
from trademind.services.risk_engine.engine import RiskEngine
from trademind.services.strategy_engine.swing import build_swing_instances
from trademind.services.strategy_engine.swing.base import SwingStrategy
from trademind.services.swing.features import DailyHistory, regime_tag
from trademind.services.swing.universe import load_universe, load_universe_named
from trademind.shared.config import AppConfig
from trademind.shared.enums import Segment
from trademind.shared.models import Instrument


@dataclass(frozen=True)
class SwingScanHit:
    strategy: str
    symbol: str
    day: date
    close: float
    stop: float
    risk_pct: float
    qty: int
    notional: float
    reason: str


@dataclass(frozen=True)
class PairScanHit:
    pair: str
    sector: str
    day: date
    z_score: float
    corr: float
    beta: float
    sigma_pct: float
    ar1_phi: float
    action: str  # "LONG_SPREAD" | "SHORT_SPREAD" | "WATCH"


@dataclass(frozen=True)
class ScanReport:
    as_of: date
    regime: str
    symbols_scanned: int
    swing_hits: list[SwingScanHit]
    pair_hits: list[PairScanHit]


def scan_daily_opportunities(
    cfg: AppConfig,
    source: DataSource,
    as_of: date,
    *,
    universe_name: str | None = None,
    strategies: list[SwingStrategy] | None = None,
    pair_cfg: PairConfig | None = None,
) -> ScanReport:
    """Scan latest daily bars up to ``as_of`` across swing strategies and sector pairs."""
    sw = cfg.settings.swing
    if universe_name is not None:
        universe = load_universe_named(cfg, universe_name)
    else:
        universe = load_universe(cfg)
    instances = strategies if strategies is not None else build_swing_instances(cfg.strategies.swing)
    p_cfg = pair_cfg or PairConfig()
    warmup_days = sw.warmup_days if sw is not None else 500
    load_start = as_of - timedelta(days=warmup_days)

    regime_sym = sw.regime_symbol if sw is not None else cfg.settings.market_symbol
    reg_bars = source.get_bars(regime_sym, "day", load_start, as_of)
    regime = "UNCLASSIFIED"
    effective_day = as_of
    if not reg_bars.empty:
        rh = DailyHistory(regime_sym, reg_bars)
        t_last = len(rh.dates) - 1
        effective_day = rh.dates[t_last]
        v_reg = rh.view(t_last)
        regime = regime_tag(
            float(v_reg.close[t_last]),
            float(v_reg.f["sma50"][t_last]),
            float(v_reg.f["sma200"][t_last]),
        )

    risk_engine = RiskEngine(sw.risk.as_risk_config()) if sw is not None else RiskEngine(cfg.settings.risk)
    members = sorted(universe.tradable_on(effective_day) or set(universe.data_symbols()))
    swing_hits: list[SwingScanHit] = []
    scanned = 0

    for sym in members:
        bars = source.get_bars(sym, "day", load_start, effective_day)
        if bars.empty:
            continue
        scanned += 1
        dh = DailyHistory(sym, bars)
        n = len(dh.dates)
        inst = Instrument(
            symbol=sym,
            exchange="NSE",
            kind="stock",
            trade_segment=Segment.EQ_DELIVERY,
            lot_size=1,
            tick_size=0.05,
            has_volume=True,
        )
        start_i = max(0, n - 260)
        for st in instances:
            sig = None
            for i in range(start_i, n):
                sig = st.on_close(dh.view(i))
            if sig is not None and not (st.block_bear_regime and regime == "BEAR"):
                c = float(dh.view(n - 1).close[-1])
                qty = risk_engine.size(c, sig.stop, inst)
                swing_hits.append(
                    SwingScanHit(
                        strategy=st.instance_id,
                        symbol=sym,
                        day=dh.dates[-1],
                        close=c,
                        stop=float(sig.stop),
                        risk_pct=float(sig.features.get("risk_pct", (c - sig.stop) / c * 100.0)),
                        qty=qty,
                        notional=float(qty * c),
                        reason=sig.reason,
                    )
                )

    pair_hits: list[PairScanHit] = []
    for sym_a, sym_b, sector in DEFAULT_SECTOR_PAIRS:
        ba = source.get_bars(sym_a, "day", load_start, effective_day)
        bb = source.get_bars(sym_b, "day", load_start, effective_day)
        if ba.empty or bb.empty:
            continue
        aligned = align_pair_bars(ba, bb)
        if len(aligned) < p_cfg.lookback:
            continue
        ca = aligned["close_a"].to_numpy(dtype=float)[-p_cfg.lookback :]
        cb = aligned["close_b"].to_numpy(dtype=float)[-p_cfg.lookback :]
        stats = compute_pair_stats(ca, cb)
        if stats is None:
            continue
        _, beta, z_now, r_std, corr, phi = stats
        sig_pct = float(r_std / ca[-1])
        action = "WATCH"
        if (
            p_cfg.min_beta <= beta <= p_cfg.max_beta
            and corr >= p_cfg.min_corr
            and phi <= p_cfg.max_ar1_phi
            and sig_pct >= p_cfg.min_sigma_pct
            and p_cfg.z_entry <= abs(z_now) < p_cfg.z_stop
        ):
            action = "LONG_SPREAD" if z_now <= -p_cfg.z_entry else "SHORT_SPREAD"
        if action != "WATCH" or abs(z_now) >= 1.5:
            pair_hits.append(
                PairScanHit(
                    pair=f"{sym_a}/{sym_b}",
                    sector=sector,
                    day=aligned["day"].iloc[-1],
                    z_score=float(z_now),
                    corr=float(corr),
                    beta=float(beta),
                    sigma_pct=sig_pct * 100.0,
                    ar1_phi=float(phi),
                    action=action,
                )
            )
    pair_hits.sort(key=lambda h: abs(h.z_score), reverse=True)
    return ScanReport(
        as_of=effective_day,
        regime=regime,
        symbols_scanned=scanned,
        swing_hits=sorted(swing_hits, key=lambda h: (h.strategy, h.symbol)),
        pair_hits=pair_hits,
    )


def format_scan_report(rep: ScanReport) -> str:
    """Format EOD swing and pair scan results into compact text."""
    lines = [
        f"EOD Scan ({rep.as_of.isoformat()} | Regime: {rep.regime} | Scanned {rep.symbols_scanned} stocks)",
        "",
        f"Swing signals ({len(rep.swing_hits)}):",
    ]
    if not rep.swing_hits:
        lines.append("  (none)")
    for h in rep.swing_hits:
        lines.append(
            f"  [{h.strategy:24s}] {h.symbol:12s} day={h.day} close=Rs.{h.close:8.2f} "
            f"stop=Rs.{h.stop:8.2f} ({h.risk_pct:.2f}%) qty={h.qty} (Rs.{h.notional:,.0f}) | {h.reason}"
        )
    lines.extend(["", f"Pair candidates |Z| >= 1.5 ({len(rep.pair_hits)}):"])
    if not rep.pair_hits:
        lines.append("  (none)")
    for p in rep.pair_hits:
        lines.append(
            f"  [{p.action:12s}] {p.pair:22s} ({p.sector:8s}) day={p.day} Z={p.z_score:+5.2f} "
            f"corr={p.corr:.2f} phi={p.ar1_phi:.2f} beta={p.beta:.2f} 1s={p.sigma_pct:.2f}%"
        )
    return "\n".join(lines)
