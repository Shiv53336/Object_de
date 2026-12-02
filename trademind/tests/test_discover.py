"""Tests for walk-forward feature/rule discovery and exit diagnostics."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from trademind.services.learning.discover import (
    exit_profile,
    format_discovery,
    walk_forward_linear,
    walk_forward_rules,
)
from trademind.shared.exceptions import HoldoutAccessError


def _synthetic_events(n_per_year: int = 240, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    for yr in (2020, 2021, 2022, 2023):
        dates = pd.date_range(f"{yr}-01-05 10:00", periods=n_per_year, freq="B", tz="Asia/Kolkata")
        dates = [d for d in dates if d.year == yr]
        for d in dates:
            risk_pct = float(rng.uniform(0.15, 0.90))
            trend_ok = bool(rng.integers(0, 2))
            noise = float(rng.normal(0.0, 0.5))
            # True edge exists only when risk_pct >= 0.45 and trend_ok is True
            net_r = (0.45 if (risk_pct >= 0.45 and trend_ok) else -0.25) + noise
            rows.append(
                {
                    "ts": d,
                    "symbol": "AAA",
                    "f_risk_pct": risk_pct,
                    "f_trend_agrees": trend_ok,
                    "f_noise": float(rng.normal()),
                    "gross_r": net_r + 0.10,
                    "cost_r": 0.10,
                    "net_r": net_r,
                    "mfe_r": max(0.1, 1.2 if net_r > 0 else 0.3),
                    "exit_reason": "TARGET" if net_r > 0.5 else "STOP",
                }
            )
    return pd.DataFrame(rows)


def test_walk_forward_rules_and_linear_recover_signal_out_of_sample() -> None:
    df = _synthetic_events()
    holdout = date(2026, 5, 1)
    rules_rep = walk_forward_rules(df, holdout, min_train=40)
    lin_rep = walk_forward_linear(df, holdout, min_train=80, top_frac=0.30)

    assert len(rules_rep.years) == 3  # 2021, 2022, 2023
    assert rules_rep.mean_r > 0.15
    assert rules_rep.positive_years == (3, 3)
    assert rules_rep.beat_base_years == (3, 3)

    assert len(lin_rep.years) == 3
    assert lin_rep.mean_r > 0.10
    top_names = {n for n, _ in lin_rep.top_weights[:2]}
    assert top_names <= {"risk_pct", "trend_agrees"}
    assert "Pooled out-of-sample" in format_discovery(lin_rep)


def test_walk_forward_rejects_holdout_rows() -> None:
    df = _synthetic_events(n_per_year=30)
    df.loc[df.index[-1], "ts"] = pd.Timestamp("2026-05-04 10:00", tz="Asia/Kolkata")
    with pytest.raises(HoldoutAccessError):
        walk_forward_rules(df, date(2026, 5, 1), min_train=10)


def test_walk_forward_has_zero_test_year_leakage() -> None:
    df1 = _synthetic_events()
    df2 = df1.copy()
    mask_2022 = pd.to_datetime(df2["ts"]).dt.year == 2022
    df2.loc[mask_2022, "net_r"] = -5.0  # corrupt 2022 outcomes
    r1 = walk_forward_rules(df1, date(2026, 5, 1), min_train=40)
    r2 = walk_forward_rules(df2, date(2026, 5, 1), min_train=40)
    # Rule chosen for 2022 depends only on < 2022, so it must be identical!
    y22_1 = [y for y in r1.years if y.year == 2022][0]
    y22_2 = [y for y in r2.years if y.year == 2022][0]
    assert y22_1.rule == y22_2.rule


def test_exit_profile_computes_reach_and_be1_floor() -> None:
    df = pd.DataFrame(
        {
            "net_r": [-1.1, -1.1, 1.9, 0.4],
            "gross_r": [-1.0, -1.0, 2.0, 0.5],
            "cost_r": [0.1, 0.1, 0.1, 0.1],
            "mfe_r": [0.2, 1.2, 2.1, 0.7],
            "exit_reason": ["STOP", "STOP", "TARGET", "SQUAREOFF"],
        }
    )
    prof = exit_profile(df)
    assert prof["n"] == 4
    assert prof["trap_rate"] == pytest.approx(0.25)
    assert prof["giveback_rate"] == pytest.approx(0.25)
    assert prof["reach_1.0r"] == pytest.approx(0.50)
    assert prof["be1_floor_r"] == pytest.approx((-1.1 + 0.0 + 1.9 + 0.4) / 4)


def test_cli_discover_events_roundtrip(monkeypatch, tmp_path) -> None:
    from typer.testing import CliRunner

    from trademind.cli import app
    from trademind.services.events.store import write_chunk

    monkeypatch.setenv("TRADEMIND_DATA_DIR", str(tmp_path))
    df = _synthetic_events(n_per_year=60)
    df["detector"] = "orb_break"
    df["timeframe"] = "5minute"
    df["side"] = "LONG"
    write_chunk(tmp_path / "events", "2020-Q1", df, {"start": "2020-01-01", "end": "2023-12-31"})
    r = CliRunner().invoke(
        app, ["discover", "--source", "events", "--detector", "orb_break", "--min-train", "20"]
    )
    assert r.exit_code == 0, r.output
    assert "Dataset (events" in r.output and "walk_forward_rules" in r.output
