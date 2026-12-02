"""Live paper-trading snapshot builder for real-time UI monitoring (per trade & per strategy)."""

from __future__ import annotations

import json
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from trademind.database.journal import jsonable
from trademind.shared.clock import IST
from trademind.shared.enums import Side


def _iso_ist(val: Any) -> str | None:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    ts = pd.Timestamp(val)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return ts.tz_convert(IST).isoformat()


def summarize_live_payload(
    *,
    run_id: str | None,
    day: date | str | None,
    status: str,
    source: str,
    instances: list[str],
    open_positions: list[dict[str, Any]],
    closed_trades: list[dict[str, Any]],
    updated_at: str | None = None,
    last_bar_ts: str | None = None,
    health: str = "",
) -> dict[str, Any]:
    """Aggregate open MTM positions and closed trades into totals and strategy-wise P&L."""
    by_strat: dict[str, dict[str, Any]] = {}

    def _bucket(iid: str) -> dict[str, Any]:
        return by_strat.setdefault(
            iid,
            {
                "instance_id": iid,
                "open_count": 0,
                "closed_count": 0,
                "wins": 0,
                "losses": 0,
                "win_rate": 0.0,
                "realized_pnl": 0.0,
                "unrealized_pnl": 0.0,
                "total_pnl": 0.0,
                "total_r": 0.0,
                "costs": 0.0,
            },
        )

    for iid in instances:
        _bucket(iid)

    for pos in open_positions:
        b = _bucket(str(pos["instance_id"]))
        b["open_count"] += 1
        b["unrealized_pnl"] += float(pos["unrealized_pnl"])
        b["total_pnl"] += float(pos["unrealized_pnl"])
        b["total_r"] += float(pos["unrealized_r"])

    for tr in closed_trades:
        b = _bucket(str(tr["instance_id"]))
        net = float(tr["net_pnl"])
        b["closed_count"] += 1
        if net > 0.0:
            b["wins"] += 1
        elif net < 0.0:
            b["losses"] += 1
        b["realized_pnl"] += net
        b["total_pnl"] += net
        b["total_r"] += float(tr["r_multiple"])
        b["costs"] += float(tr.get("costs", 0.0))

    for b in by_strat.values():
        b["win_rate"] = (b["wins"] / b["closed_count"]) if b["closed_count"] > 0 else 0.0

    summary_rows = sorted(
        by_strat.values(),
        key=lambda r: (-abs(r["open_count"] + r["closed_count"]) > 0, -r["total_pnl"], r["instance_id"]),
    )
    total_closed = sum(b["closed_count"] for b in summary_rows)
    total_wins = sum(b["wins"] for b in summary_rows)
    total_losses = sum(b["losses"] for b in summary_rows)
    realized = sum(b["realized_pnl"] for b in summary_rows)
    unrealized = sum(b["unrealized_pnl"] for b in summary_rows)

    return jsonable({
        "run_id": run_id,
        "day": day.isoformat() if isinstance(day, date) else day,
        "status": status,
        "source": source,
        "updated_at": updated_at or datetime.now(IST).isoformat(),
        "last_bar_ts": last_bar_ts,
        "health": health,
        "totals": {
            "open_count": len(open_positions),
            "closed_count": total_closed,
            "wins": total_wins,
            "losses": total_losses,
            "win_rate": (total_wins / total_closed) if total_closed > 0 else 0.0,
            "realized_pnl": realized,
            "unrealized_pnl": unrealized,
            "total_pnl": realized + unrealized,
            "total_costs": sum(b["costs"] for b in summary_rows),
            "total_r": sum(b["total_r"] for b in summary_rows),
        },
        "strategy_summary": summary_rows,
        "open_positions": open_positions,
        "closed_trades": closed_trades,
    })


def build_runner_snapshot(
    *,
    run_id: str,
    day: date,
    status: str,
    instances: list[str],
    positions: dict[tuple[str, str], Any],
    closed_trades: list[Any],
    latest_bars: dict[str, list[dict]],
    last_bar_ts: pd.Timestamp | None,
    health: str,
) -> dict[str, Any]:
    """Build a live snapshot payload directly from ``LivePaperRunner`` memory state."""
    open_rows: list[dict[str, Any]] = []
    for (_, sym), pos in sorted(positions.items()):
        sig = pos.order.signal
        qty = int(pos.order.qty)
        entry_px = float(pos.entry_price)
        rows = latest_bars.get(sym, [])
        ltp = float(rows[-1]["close"]) if rows else entry_px
        sign = 1.0 if pos.side == Side.LONG else -1.0
        unr_pnl = sign * (ltp - entry_px) * qty
        rpu = abs(entry_px - float(sig.stop))
        unr_r = (unr_pnl / (qty * rpu)) if (qty > 0 and rpu > 0.0) else 0.0
        open_rows.append({
            "instance_id": sig.instance_id,
            "symbol": sym,
            "side": str(pos.side),
            "qty": qty,
            "entry_ts": _iso_ist(pos.entry_ts),
            "entry_price": entry_px,
            "ltp": ltp,
            "stop": float(sig.stop),
            "target": float(sig.target) if sig.target is not None else None,
            "risk_per_unit": rpu,
            "notional": entry_px * qty,
            "unrealized_pnl": unr_pnl,
            "unrealized_r": unr_r,
        })

    closed_rows: list[dict[str, Any]] = []
    for t in closed_trades:
        closed_rows.append({
            "trade_id": t.trade_id,
            "instance_id": t.instance_id,
            "symbol": t.symbol,
            "side": str(t.side),
            "qty": int(t.qty),
            "entry_ts": _iso_ist(t.entry_ts),
            "exit_ts": _iso_ist(t.exit_ts),
            "entry_price": float(t.entry_price),
            "exit_price": float(t.exit_price),
            "exit_reason": str(t.exit_reason),
            "gross_pnl": float(t.gross_pnl),
            "costs": float(t.costs),
            "net_pnl": float(t.net_pnl),
            "r_multiple": float(t.r_multiple),
            "stop": float(t.stop),
            "target": float(t.target) if t.target is not None else None,
        })

    return summarize_live_payload(
        run_id=run_id,
        day=day,
        status=status,
        source="live_stream",
        instances=instances,
        open_positions=open_rows,
        closed_trades=closed_rows,
        last_bar_ts=_iso_ist(last_bar_ts),
        health=health,
    )


def write_live_snapshot(path: Path, payload: dict[str, Any]) -> None:
    """Atomically persist live snapshot JSON using UTF-8 encoding."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_live_snapshot(path: Path) -> dict[str, Any] | None:
    """Read live snapshot JSON if present and valid."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def live_payload_from_journal_run(run: dict[str, Any], trades_df: pd.DataFrame) -> dict[str, Any]:
    """Build live-format summary payload from a finished or running journal paper run."""
    closed_rows: list[dict[str, Any]] = []
    if not trades_df.empty:
        for t in trades_df.sort_values("exit_ts").to_dict("records"):
            closed_rows.append({
                "trade_id": t["trade_id"],
                "instance_id": t["instance_id"],
                "symbol": t["symbol"],
                "side": str(t["side"]),
                "qty": int(t["qty"]),
                "entry_ts": _iso_ist(t["entry_ts"]),
                "exit_ts": _iso_ist(t["exit_ts"]),
                "entry_price": float(t["entry_price"]),
                "exit_price": float(t["exit_price"]),
                "exit_reason": str(t["exit_reason"]),
                "gross_pnl": float(t["gross_pnl"]),
                "costs": float(t["costs"]),
                "net_pnl": float(t["net_pnl"]),
                "r_multiple": float(t["r_multiple"]),
                "stop": float(t["stop"]),
                "target": float(t["target"]) if t.get("target") is not None else None,
            })

    return summarize_live_payload(
        run_id=str(run["run_id"]),
        day=str(run.get("period_end") or run.get("period_start") or ""),
        status=str(run.get("status", "done")),
        source="journal",
        instances=list(run.get("instances") or []),
        open_positions=[],
        closed_trades=closed_rows,
        updated_at=_iso_ist(run.get("finished_at") or run.get("started_at")),
        last_bar_ts=_iso_ist(run.get("finished_at")),
        health=str(run.get("notes") or ""),
    )
