"""T32: diagnosis of a trade set and the proposal rules."""

from __future__ import annotations

import pandas as pd
import pytest

from trademind.services.learning.diagnose import diagnose, propose


def trades(
    n: int,
    net: float,
    gross: float,
    cost: float,
    mfe: float,
    reason: str,
    year: int = 2020,
    market_up: bool = True,
) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "net_r": [net] * n,
            "gross_r": [gross] * n,
            "cost_r": [cost] * n,
            "mfe_r": [mfe] * n,
            "exit_reason": [reason] * n,
            "confirmed": pd.Timestamp(f"{year}-06-01"),
            "market_up": market_up,
        }
    )


def problems(df: pd.DataFrame) -> list[str]:
    return [p.problem for p in propose(diagnose(df, "t"))]


def test_traps_and_givebacks_are_counted() -> None:
    df = pd.concat(
        [
            trades(30, -1.1, -1.0, 0.1, 0.2, "STOP"),
            trades(10, -1.1, -1.0, 0.1, 1.3, "STOP"),
            trades(60, 1.9, 2.0, 0.1, 2.0, "TARGET"),
        ]
    )
    d = diagnose(df, "t")
    assert (d.trap, d.giveback, d.reach_1r, d.reach_2r) == (0.3, 0.1, 0.7, 0.6)
    assert d.win_rate == pytest.approx(0.6) and d.net_r == pytest.approx(
        (30 * -1.1 + 10 * -1.1 + 60 * 1.9) / 100
    )
    assert {"entries walk into traps", "winners given back"} <= set(problems(df))


def test_no_edge_before_costs_and_costs_eat_edge() -> None:
    assert problems(trades(50, -0.2, -0.1, 0.1, 0.8, "TIME"))[0] == "no edge before costs"
    assert problems(trades(50, -0.05, 0.05, 0.1, 0.8, "TIME"))[0] == "costs eat the edge"


def test_regime_decay_and_stability() -> None:
    up = pd.concat([trades(120, 0.3, 0.4, 0.1, 1.5, "TARGET", y) for y in (2016, 2017, 2018)])
    down = pd.concat(
        [trades(120, -0.3, -0.2, 0.1, 0.4, "STOP", y, market_up=False) for y in (2024, 2025, 2026)]
    )
    df = pd.concat([up, down])
    d = diagnose(df, "t")
    assert (
        d.positive_years == (3, 6) and d.recent_r == pytest.approx(-0.3) and d.earlier_r == pytest.approx(0.3)
    )
    found = problems(df)
    assert "depends on the market regime" in found and "the edge is fading" in found
    assert "unstable from year to year" not in found  # 3 of 6 is not below half
    assert "unstable from year to year" in problems(
        pd.concat([df, trades(20, -0.5, -0.4, 0.1, 0.3, "STOP", 2019)])
    )


def test_missing_columns_are_skipped() -> None:
    d = diagnose(pd.DataFrame({"net_r": [0.1, -0.2, 0.3]}), "bare")
    assert d.trap is None and d.gross_r is None and d.positive_years == (0, 0)
    assert propose(d) == []
