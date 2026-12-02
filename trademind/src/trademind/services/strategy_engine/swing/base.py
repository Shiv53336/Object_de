"""Swing strategy interface: one call per symbol per session close, and exit marks for open
positions. A strategy returns proposals, never orders; the risk engine decides."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from typing import ClassVar

from trademind.services.strategy_engine.base import StrategyParams
from trademind.services.swing.features import DailyView
from trademind.shared.config import SwingInstanceConfig
from trademind.shared.enums import ExitReason, Side
from trademind.shared.exceptions import ConfigError
from trademind.shared.models import Signal

_REGISTRY: dict[str, type[SwingStrategy]] = {}


def register_swing(cls: type[SwingStrategy]) -> type[SwingStrategy]:
    if cls.id in _REGISTRY and _REGISTRY[cls.id] is not cls:
        raise ValueError(f"duplicate swing strategy id {cls.id}")
    _REGISTRY[cls.id] = cls
    return cls


def available_swing() -> list[str]:
    return sorted(_REGISTRY)


def _clean(x: float) -> float | None:
    return float(x) if x is not None and math.isfinite(x) else None


class SwingStrategy(ABC):
    id: ClassVar[str]
    version: ClassVar[str]
    Params: ClassVar[type[StrategyParams]] = StrategyParams
    timeframe = "day"
    block_bear_regime: ClassVar[bool] = False

    def __init__(self, params: dict | None = None) -> None:
        self.params = self.Params.model_validate(params or {})

    @property
    def instance_id(self) -> str:
        return f"{self.id}@day"

    def signal(self, view: DailyView, stop: float, reason: str, extra: dict) -> Signal:
        close = float(view.close[-1])
        features = {"close": close, "risk_pct": (close - stop) / close * 100,
                    **{k: (_clean(v) if isinstance(v, float) else v) for k, v in extra.items()}}
        return Signal(strategy_id=self.id, strategy_version=self.version, timeframe="day",
                      symbol=view.symbol, ts=view.ts, side=Side.LONG, stop=float(stop), target=None,
                      time_exit=None, features=features, reason=reason)

    @abstractmethod
    def on_close(self, view: DailyView) -> Signal | None:
        """Called after each session's close for each member symbol with no position or pending entry."""

    @abstractmethod
    def exit_mark(self, view: DailyView, held_days: int) -> ExitReason | None:
        """Called after each session's close for an open position; held_days is 1 on the entry day.
        A reason returned here exits the position at the next session's open."""


def build_swing_instances(configs: list[SwingInstanceConfig], only: set[str] | None = None
                          ) -> list[SwingStrategy]:
    out: list[SwingStrategy] = []
    for ic in configs:
        if not ic.enabled or (only is not None and ic.instance_id not in only):
            continue
        cls = _REGISTRY.get(ic.id)
        if cls is None:
            raise ConfigError(f"enabled swing strategy {ic.id!r} is not implemented")
        out.append(cls(ic.params))
    if only is not None:
        missing = only - {s.instance_id for s in out}
        if missing:
            raise ConfigError(f"unknown or disabled swing instances: {sorted(missing)}")
    return sorted(out, key=lambda s: s.instance_id)
