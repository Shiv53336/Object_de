"""Event detectors (STRATEGIES Part F, T24). Not tradable strategies: see detectors.py."""

from trademind.services.strategy_engine.events.detectors import (
    available_detectors,
    build_detectors,
)

__all__ = ["available_detectors", "build_detectors"]
