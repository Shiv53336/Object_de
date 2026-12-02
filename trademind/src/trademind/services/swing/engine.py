"""Daily swing simulator (PLAN 5.2a). Paper fills only.

On each session t, in this order: (1) stops at the open, then marked exits at the open, then stops
inside the day; (2) pending entries fill at the open or are cancelled; (3) strategies see the close
of t and approved signals queue an entry for the next open; (4) open positions get exit marks.
Positions still open after the last session close at that close with reason PERIOD_END.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, time

from trademind.services.paper_broker.costs import compute_costs, slippage_fraction
from trademind.services.risk_engine.engine import RiskEngine
from trademind.services.strategy_engine.swing.base import SwingStrategy
from trademind.services.swing.features import DailyHistory, regime_tag
from trademind.services.swing.universe import Universe
from trademind.shared.clock import at
from trademind.shared.config import CostsConfig
from trademind.shared.enums import ExitReason, RejectReason, Segment, Side
from trademind.shared.models import Instrument, Signal, Trade

OPEN_FILL = time(9, 15)   # fills at a session's open are stamped at its open
CLOSE_FILL = time(15, 30)  # fills inside the day or at the close; the minute is unknown from daily bars


def swing_instrument(symbol: str) -> Instrument:
    return Instrument(symbol, "NSE", "stock", Segment.EQ_DELIVERY, 1, 0.05, True)


@dataclass
class _Pending:
    sid: str
    signal: Signal
    qty: int
    regime: str


@dataclass
class _Open:
    sid: str
    signal: Signal
    qty: int
    regime: str
    entry_price: float
    entry_ts: object
    held: int = 1
    max_high: float = 0.0
    min_low: float = 0.0
    mark: ExitReason | None = None


@dataclass
class SwingResult:
    signals: list[dict] = field(default_factory=list)
    trades: list[Trade] = field(default_factory=list)


class SwingSimulator:
    def __init__(self, instances: list[SwingStrategy], histories: dict[str, DailyHistory],
                 universe: Universe, risk: RiskEngine, costs: CostsConfig, run_id: str,
                 regime: DailyHistory | None = None) -> None:
        self.instances = sorted(instances, key=lambda x: x.instance_id)
        self.by_id = {x.instance_id: x for x in self.instances}
        self.hist = histories
        self.universe = universe
        self.risk = risk
        self.costs = costs
        self.run_id = run_id
        self.regime = regime
        self.slip = slippage_fraction(Segment.EQ_DELIVERY, costs)
        self.pending: dict[tuple[str, str], _Pending] = {}
        self.open: dict[tuple[str, str], _Open] = {}
        self.res = SwingResult()
        self._records: dict[str, dict] = {}
        self._sig_seq = self._trade_seq = 0

    # ---- helpers -------------------------------------------------------------------------------
    def _regime_on(self, day: date) -> str:
        if self.regime is None:
            return "UNCLASSIFIED"
        i = self.regime.row(day)
        if i is None:
            return "UNCLASSIFIED"
        v = self.regime.view(i)
        return regime_tag(float(v.close[-1]), float(v.f["sma50"][-1]), float(v.f["sma200"][-1]))

    def _count(self, book: dict, iid: str) -> int:
        return sum(1 for k in book if k[0] == iid)

    def _close(self, key: tuple[str, str], pos: _Open, raw: float, reason: ExitReason, ts) -> None:
        sig, qty = pos.signal, pos.qty
        exit_price = raw * (1 - self.slip)
        gross = (exit_price - pos.entry_price) * qty
        costs = compute_costs(Segment.EQ_DELIVERY, pos.entry_price * qty, exit_price * qty, self.costs).total
        rpu = abs(pos.entry_price - sig.stop)
        net = gross - costs
        self._trade_seq += 1
        trade = Trade(
            trade_id=f"{self.run_id[:8]}-t{self._trade_seq:06d}", run_id=self.run_id, signal_id=pos.sid,
            strategy_id=sig.strategy_id, strategy_version=sig.strategy_version, timeframe="day",
            instance_id=sig.instance_id, symbol=sig.symbol, side=Side.LONG, qty=qty, signal_ts=sig.ts,
            entry_ts=pos.entry_ts, entry_price=pos.entry_price, exit_ts=ts, exit_price=exit_price,
            exit_reason=reason, stop=sig.stop, target=None, risk_per_unit=rpu, gross_pnl=gross,
            costs=costs, net_pnl=net, r_multiple=net / (qty * rpu),
            mfe_r=max(0.0, pos.max_high - pos.entry_price) / rpu,
            mae_r=max(0.0, pos.entry_price - pos.min_low) / rpu,
            features=dict(sig.features),
            context={"market_regime": pos.regime, "holding_days": pos.held},
        )
        del self.open[key]
        self.risk.on_trade_closed(trade)
        self.res.trades.append(trade)

    def _reject_pending(self, key: tuple[str, str], reason: RejectReason) -> None:
        p = self.pending.pop(key)
        rec = self._records[p.sid]
        rec["approved"] = False
        rec["reject_reason"] = str(reason)

    # ---- one session -----------------------------------------------------------------------------
    def step(self, day: date) -> None:
        self.risk.start_day(day)
        regime = self._regime_on(day)
        # 1. open positions: stop at the open, marked exit at the open, stop inside the day
        for key in sorted(self.open):
            pos = self.open[key]
            h = self.hist[key[1]]
            i = h.row(day)
            if i is None:
                continue
            o, hi, lo, _ = h.bar(i)
            pos.held += 1
            stop = pos.signal.stop
            if o <= stop:
                self._close(key, pos, o, ExitReason.STOP, at(day, OPEN_FILL))
                continue
            if pos.mark is not None:
                self._close(key, pos, o, pos.mark, at(day, OPEN_FILL))
                continue
            pos.max_high, pos.min_low = max(pos.max_high, hi), min(pos.min_low, lo)
            if lo <= stop:
                self._close(key, pos, stop, ExitReason.STOP, at(day, CLOSE_FILL))
        # 2. pending entries fill at the open, or are cancelled if the open is at or below the stop
        for key in sorted(self.pending):
            h = self.hist[key[1]]
            i = h.row(day)
            if i is None:
                continue  # waits for the symbol's next session
            o, hi, lo, _ = h.bar(i)
            p = self.pending[key]
            if o <= p.signal.stop:
                self._reject_pending(key, RejectReason.ENTRY_THROUGH_STOP)
                continue
            del self.pending[key]
            pos = _Open(p.sid, p.signal, p.qty, p.regime, o * (1 + self.slip), at(day, OPEN_FILL),
                        held=1, max_high=hi, min_low=lo)
            self.open[key] = pos
            if lo <= p.signal.stop:  # stops apply from the entry day onward
                self._close(key, pos, p.signal.stop, ExitReason.STOP, at(day, CLOSE_FILL))
        # 3. signals on the close
        members = self.universe.tradable_on(day)
        signals: list[Signal] = []
        for strat in self.instances:
            for sym in sorted(members):
                h = self.hist.get(sym)
                i = h.row(day) if h is not None else None
                if i is None:
                    continue
                sig = strat.on_close(h.view(i))
                if sig is not None and not (strat.block_bear_regime and regime == "BEAR"):
                    signals.append(sig)
        signals.sort(key=lambda s: (s.instance_id, s.symbol))
        for sig in signals:
            self._decide(sig, regime, day)
        # 4. exit marks for open positions, on the close
        for key in sorted(self.open):
            pos = self.open[key]
            h = self.hist[key[1]]
            i = h.row(day)
            if i is None:
                continue
            pos.mark = self.by_id[key[0]].exit_mark(h.view(i), pos.held)

    def _decide(self, sig: Signal, regime: str, day: date) -> None:
        iid, sym = sig.instance_id, sig.symbol
        h = self.hist[sym]
        ref = float(h.bar(h.row(day))[3])
        key = (iid, sym)
        dec = self.risk.evaluate(sig, ref, swing_instrument(sym),
                                 open_positions=self._count(self.open, iid),
                                 pending=self._count(self.pending, iid),
                                 has_position_or_pending=key in self.open or key in self.pending)
        self._sig_seq += 1
        sid = f"{self.run_id[:8]}-s{self._sig_seq:07d}"
        self._records[sid] = {
            "signal_id": sid, "run_id": self.run_id, "instance_id": iid, "strategy_id": sig.strategy_id,
            "strategy_version": sig.strategy_version, "timeframe": "day", "symbol": sym, "ts": sig.ts,
            "side": str(sig.side), "stop": sig.stop, "target": None, "ref_price": ref,
            "approved": dec.approved, "reject_reason": None if dec.reason is None else str(dec.reason),
            "qty": dec.qty, "reason": sig.reason, "features": sig.features,
        }
        if dec.approved:
            self.pending[key] = _Pending(sid, sig, dec.qty, regime)

    # ---- the run ---------------------------------------------------------------------------------
    def finish(self, last_day: date) -> SwingResult:
        """Closes what is still open at its last close on or before `last_day` (PERIOD_END) and
        cancels pending entries that never got a next session (no_next_bar)."""
        for key in sorted(self.open):
            pos = self.open[key]
            h = self.hist[key[1]]
            rows = [i for i, d in enumerate(h.dates) if d <= last_day]
            i = rows[-1]
            self._close(key, pos, float(h.bar(i)[3]), ExitReason.PERIOD_END, at(h.dates[i], CLOSE_FILL))
        for key in sorted(self.pending):
            self._reject_pending(key, RejectReason.NO_NEXT_BAR)
        self.res.signals = list(self._records.values())
        return self.res

    def run(self, sessions: list[date]) -> SwingResult:
        for d in sessions:
            self.step(d)
        return self.finish(sessions[-1])
