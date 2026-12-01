"""T28 live recorder: per-minute summaries, 10-second depth snapshots and option OI (D48).

Read-only. Fed raw Kite `MODE_FULL` tick dicts (any thread) and a clock (main thread); writes
completed minutes and depth snapshots every `flush_every` to `out_dir`, appending to the day's files
without duplicates, atomically. Nothing is filled in: a minute with no ticks has no row.
"""

from __future__ import annotations

import json
import math
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from trademind.services.recording.delta import DeltaState, classify
from trademind.shared.clock import IST

DEPTH_EVERY = pd.Timedelta(seconds=10)
FLUSH_EVERY = pd.Timedelta(minutes=5)
STALE = pd.Timedelta(seconds=30)

FILES = {"stock": "stocks_1m", "index": "index_1m", "fut": "index_1m", "opt": "options_1m"}
KEYS = {
    "stocks_1m": ["symbol", "minute"],
    "index_1m": ["symbol", "minute"],
    "options_1m": ["symbol", "minute"],
    "depth_10s": ["symbol", "ts"],
}


@dataclass(frozen=True)
class Inst:
    symbol: str  # tradingsymbol
    kind: str  # stock | index | fut | opt
    underlying: str = ""  # options and futures: NIFTY / BANKNIFTY
    expiry: str = ""
    strike: float = math.nan
    opt: str = ""  # CE / PE


@dataclass
class _Minute:
    open: float
    high: float
    low: float
    close: float
    volume: int = 0
    buy: int = 0
    sell: int = 0
    by_quote: int = 0
    by_tick: int = 0
    unknown: int = 0
    ticks: int = 0
    tbq_sum: float = 0.0
    tsq_sum: float = 0.0
    book_n: int = 0
    tbq: float | None = None
    tsq: float | None = None
    bid: float | None = None
    ask: float | None = None
    spread_sum: float = 0.0
    spread_n: int = 0
    oi: float | None = None
    partial: bool = False


def _ts(tick: dict, received: pd.Timestamp) -> pd.Timestamp:
    raw = tick.get("exchange_timestamp") or tick.get("last_trade_time")
    if isinstance(raw, datetime):
        ts = pd.Timestamp(raw)
        return ts.tz_localize(IST) if ts.tzinfo is None else ts.tz_convert(IST)
    return received


def _levels(tick: dict, side: str) -> list[dict]:
    return [x for x in ((tick.get("depth") or {}).get(side) or []) if isinstance(x, dict)]


def _top(tick: dict, side: str) -> float | None:
    lv = _levels(tick, side)
    p = lv[0].get("price") if lv else None
    return float(p) if p else None


@dataclass
class Recorder:
    instruments: dict[int, Inst]
    out_dir: Path
    depth_every: pd.Timedelta = DEPTH_EVERY
    flush_every: pd.Timedelta = FLUSH_EVERY
    stale: pd.Timedelta = STALE
    minutes: dict[tuple[int, pd.Timestamp], _Minute] = field(default_factory=dict)
    states: dict[int, DeltaState] = field(default_factory=dict)
    latest: dict[int, tuple[pd.Timestamp, dict]] = field(default_factory=dict)
    depth_rows: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=lambda: {"ticks": 0, "stalls": [], "flushes": 0, "strike_changes": []})

    def __post_init__(self) -> None:
        self._lock = threading.Lock()
        self._next_depth: pd.Timestamp | None = None
        self._last_flush: pd.Timestamp | None = None
        self._last_tick: pd.Timestamp | None = None
        self._started: set[int] = set()
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def add_instruments(self, new: dict[int, Inst], note: str = "") -> None:
        with self._lock:
            self.instruments.update(new)
            if note:
                self.meta["strike_changes"].append(note)

    # ---- ticks (Kite's thread) -------------------------------------------------------------
    def on_ticks(self, ticks: list[dict], received: pd.Timestamp) -> None:
        with self._lock:
            for t in ticks:
                inst = self.instruments.get(int(t.get("instrument_token", -1)))
                price = t.get("last_price")
                if inst is None or price is None:
                    continue
                self._add(int(t["instrument_token"]), inst, t, float(price), _ts(t, received), received)

    def _add(
        self, token: int, inst: Inst, t: dict, price: float, ts: pd.Timestamp, received: pd.Timestamp
    ) -> None:
        self.meta["ticks"] += 1
        self._last_tick = received
        bid, ask = _top(t, "buy"), _top(t, "sell")
        vol = t.get("volume_traded")
        c = classify(
            self.states.setdefault(token, DeltaState()), price, None if vol is None else int(vol), bid, ask
        )
        minute = ts.floor("min")
        m = self.minutes.get((token, minute))
        if m is None:
            m = self.minutes[(token, minute)] = _Minute(price, price, price, price)
            if token not in self._started:  # the first minute after a (re)start may be incomplete
                m.partial = True
                self._started.add(token)
        m.high, m.low, m.close = max(m.high, price), min(m.low, price), price
        m.ticks += 1
        m.volume += c.new_volume
        if c.side == "buy":
            m.buy += c.new_volume
        elif c.side == "sell":
            m.sell += c.new_volume
        if c.how == "quote":
            m.by_quote += c.new_volume
        elif c.how in ("tick", "carry"):
            m.by_tick += c.new_volume
        elif c.how == "unknown":
            m.unknown += c.new_volume
        tbq, tsq = t.get("total_buy_quantity"), t.get("total_sell_quantity")
        if tbq is not None and tsq is not None:
            m.tbq, m.tsq = float(tbq), float(tsq)
            m.tbq_sum += float(tbq)
            m.tsq_sum += float(tsq)
            m.book_n += 1
        if bid is not None and ask is not None and ask >= bid:
            m.bid, m.ask = bid, ask
            m.spread_sum += ask - bid
            m.spread_n += 1
        if t.get("oi") is not None:
            m.oi = float(t["oi"])
        if inst.kind == "stock":
            self.latest[token] = (ts, t)

    # ---- clock (main thread) ---------------------------------------------------------------
    def clock(self, now: pd.Timestamp, in_market: bool = True) -> None:
        with self._lock:
            if self._next_depth is None:
                self._next_depth = now.floor("10s") + self.depth_every
            while now >= self._next_depth:
                self._snapshot(self._next_depth)
                self._next_depth += self.depth_every
            if in_market and self._last_tick is not None and now - self._last_tick > self.stale:
                stalls = self.meta["stalls"]
                if not stalls or stalls[-1]["to"] is not None:
                    stalls.append({"from": self._last_tick.isoformat(), "to": None})
            elif (
                self.meta["stalls"] and self.meta["stalls"][-1]["to"] is None and self._last_tick is not None
            ):
                self.meta["stalls"][-1]["to"] = self._last_tick.isoformat()
            if self._last_flush is None:
                self._last_flush = now
            if now - self._last_flush >= self.flush_every:
                self._flush(before=now.floor("min"))
                self._last_flush = now

    def _snapshot(self, at: pd.Timestamp) -> None:
        for token, (ts, t) in self.latest.items():
            row = {
                "symbol": self.instruments[token].symbol,
                "ts": at,
                "tick_ts": ts,
                "stale": bool(at - ts > self.stale),
                "tbq": t.get("total_buy_quantity"),
                "tsq": t.get("total_sell_quantity"),
                "last_price": t.get("last_price"),
            }
            for side, key in (("buy", "b"), ("sell", "a")):
                lv = _levels(t, side)
                for k in range(5):
                    x = lv[k] if k < len(lv) else {}
                    row[f"{key}{k + 1}_p"] = x.get("price")
                    row[f"{key}{k + 1}_q"] = x.get("quantity")
                    row[f"{key}{k + 1}_n"] = x.get("orders")
            self.depth_rows.append(row)

    # ---- writing ----------------------------------------------------------------------------
    def _rows(self, before: pd.Timestamp | None) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        done = [k for k in self.minutes if before is None or k[1] < before]
        for token, minute in sorted(done, key=lambda k: (k[1], k[0])):
            m = self.minutes.pop((token, minute))
            inst = self.instruments[token]
            row = {
                "symbol": inst.symbol,
                "minute": minute,
                "open": m.open,
                "high": m.high,
                "low": m.low,
                "close": m.close,
                "volume": m.volume,
                "buy_volume": m.buy,
                "sell_volume": m.sell,
                "by_quote": m.by_quote,
                "by_tick": m.by_tick,
                "unknown_volume": m.unknown,
                "ticks": m.ticks,
                "partial": m.partial,
            }
            if inst.kind == "stock":
                row |= {
                    "tbq_last": m.tbq,
                    "tsq_last": m.tsq,
                    "tbq_mean": m.tbq_sum / m.book_n if m.book_n else None,
                    "tsq_mean": m.tsq_sum / m.book_n if m.book_n else None,
                    "bid": m.bid,
                    "ask": m.ask,
                    "spread_mean": m.spread_sum / m.spread_n if m.spread_n else None,
                }
            if inst.kind in ("opt", "fut"):
                row |= {
                    "underlying": inst.underlying,
                    "expiry": inst.expiry,
                    "oi": m.oi,
                    "bid": m.bid,
                    "ask": m.ask,
                }
            if inst.kind == "opt":
                row |= {"strike": inst.strike, "opt": inst.opt}
            out.setdefault(FILES[inst.kind], []).append(row)
        return out

    def _flush(self, before: pd.Timestamp | None) -> None:
        tables = self._rows(before)
        if self.depth_rows:
            tables["depth_10s"] = self.depth_rows
            self.depth_rows = []
        for name, rows in tables.items():
            append_parquet(self.out_dir / f"{name}.parquet", pd.DataFrame(rows), KEYS[name])
        self.meta["flushes"] += 1

    def finish(self, now: pd.Timestamp) -> None:
        """Write everything, including the minute in progress, and the day's meta.json."""
        with self._lock:
            self._flush(before=None)
            meta = {
                **self.meta,
                "finished": now.isoformat(),
                "instruments": {
                    k: len([i for i in self.instruments.values() if i.kind == k])
                    for k in ("stock", "index", "fut", "opt")
                },
            }
            path = self.out_dir / "meta.json"
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8", newline="\n")
            os.replace(tmp, path)


def append_parquet(path: Path, new: pd.DataFrame, keys: list[str]) -> int:
    """Append rows to a day file, the newest row winning on duplicate keys; atomic. Returns rows."""
    if new.empty:
        return 0
    df = new
    if path.exists():
        df = pd.concat([pd.read_parquet(path), new], ignore_index=True)
    df = df.drop_duplicates(keys, keep="last").sort_values(keys).reset_index(drop=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)
    return len(df)
