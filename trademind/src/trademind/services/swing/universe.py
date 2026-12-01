"""Swing universe by date (T21, PLAN 9.2).

Either the stocks listed in settings.yaml (`universe: config`, id `config-<n>`), or a membership
file under the config directory with one row per stint in the index:

    symbol,kite_symbol,from,to,note
    HDFC,,2010-01-01,2023-07-12,merged into HDFCBANK

`kite_symbol` is the symbol data is stored and fetched under today; empty when Kite does not serve
the stock any more (it then has no data, and the coverage report counts it). `from` and `to` are
the first and last trading days of the stint, both included; `to` is empty for current members.
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from trademind.shared.config import AppConfig
from trademind.shared.exceptions import ConfigError

REQUIRED = ("symbol", "kite_symbol", "from", "to")


@dataclass(frozen=True)
class Stint:
    symbol: str
    kite_symbol: str | None
    start: date
    end: date | None
    note: str = ""

    def covers(self, day: date) -> bool:
        return self.start <= day and (self.end is None or day <= self.end)


@dataclass(frozen=True)
class Universe:
    id: str
    stints: tuple[Stint, ...]

    def members_on(self, day: date) -> frozenset[str]:
        """Index symbols that are members on `day`."""
        return frozenset(s.symbol for s in self.stints if s.covers(day))

    def tradable_on(self, day: date) -> frozenset[str]:
        """Data symbols (today's Kite symbols) of the members on `day` that Kite serves."""
        return frozenset(s.kite_symbol for s in self.stints if s.covers(day) and s.kite_symbol)

    def data_symbols(self) -> list[str]:
        return sorted({s.kite_symbol for s in self.stints if s.kite_symbol})


def _date(text: str, where: str) -> date:
    try:
        return date.fromisoformat(text.strip())
    except ValueError as exc:
        raise ConfigError(f"{where}: bad date {text!r}") from exc


def parse_membership(path: Path) -> tuple[Stint, ...]:
    text = path.read_text(encoding="utf-8")
    rows = list(csv.DictReader(text.splitlines()))
    if not rows or any(c not in rows[0] for c in REQUIRED):
        raise ConfigError(f"{path}: needs columns {', '.join(REQUIRED)}")
    stints = []
    for n, r in enumerate(rows, start=2):
        where = f"{path.name}:{n}"
        sym = (r["symbol"] or "").strip()
        if not sym:
            raise ConfigError(f"{where}: empty symbol")
        start = _date(r["from"], where)
        end = _date(r["to"], where) if (r["to"] or "").strip() else None
        if end is not None and end < start:
            raise ConfigError(f"{where}: 'to' is before 'from'")
        stints.append(Stint(sym, (r["kite_symbol"] or "").strip() or None, start, end,
                            (r.get("note") or "").strip()))
    by_symbol: dict[str, list[Stint]] = {}
    for s in stints:
        by_symbol.setdefault(s.symbol, []).append(s)
    for sym, ss in by_symbol.items():
        ss.sort(key=lambda s: s.start)
        for a, b in zip(ss, ss[1:], strict=False):
            if a.end is None or a.end >= b.start:
                raise ConfigError(f"{path.name}: {sym} has overlapping stints from {a.start} and {b.start}")
    return tuple(sorted(stints, key=lambda s: (s.start, s.symbol)))


def load_universe(cfg: AppConfig) -> Universe:
    """The swing universe (`swing.universe`)."""
    sw = cfg.settings.swing
    return load_universe_named(cfg, sw.universe if sw is not None else "config")


def load_universe_named(cfg: AppConfig, name: str) -> Universe:
    """`config` (the stocks in settings.yaml) or a membership file under the config directory."""
    if name == "config":
        stocks = cfg.settings.universe.stocks
        stints = tuple(Stint(s.symbol, s.symbol, date.min, None) for s in stocks)
        return Universe(f"config-{len(stocks)}", stints)
    path = Path(cfg.config_dir) / name
    if not path.exists():
        raise ConfigError(f"universe file not found: {path}")
    digest = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:12]
    return Universe(f"{Path(name).as_posix()}@{digest}", parse_membership(path))


def size_problems(u: Universe, days: list[date], expected: int, tolerance: int,
                  grace_sessions: int) -> list[str]:
    """Days whose member count is off `expected`. Within `grace_sessions` of a change the count may
    be off by up to `tolerance` (transition timing); elsewhere it must be exact."""
    counts = [len(u.members_on(d)) for d in days]
    changes = [i for i in range(1, len(days)) if u.members_on(days[i]) != u.members_on(days[i - 1])]
    out = []
    for i, (d, n) in enumerate(zip(days, counts, strict=True)):
        near = any(abs(i - c) <= grace_sessions for c in changes)
        allowed = tolerance if near else 0
        if abs(n - expected) > allowed:
            out.append(f"{d}: {n} members (expected {expected})")
    return out
