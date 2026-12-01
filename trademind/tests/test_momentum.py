"""T33: momentum scores, rebalance days, the hold-and-rebalance arithmetic (D52)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from trademind.services.momentum import (
    all_members,
    backtest,
    cagr,
    max_drawdown,
    rebalance_rows,
    scores,
    top_n,
)


def wide(n: int = 300, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2020-01-01", periods=n).date
    steady = 100 * np.exp(np.cumsum(0.002 + rng.normal(0, 0.005, n)))
    jumpy = 100 * np.exp(np.cumsum(0.002 + rng.normal(0, 0.03, n)))
    down = 100 * np.exp(np.cumsum(-0.002 + rng.normal(0, 0.005, n)))
    return pd.DataFrame({"STEADY": steady, "JUMPY": jumpy, "DOWN": down}, index=days)


def test_scores_reward_return_per_unit_of_risk() -> None:
    s = scores(wide(), 299, ["STEADY", "JUMPY", "DOWN"])
    assert list(s.index) == ["STEADY", "JUMPY", "DOWN"]
    assert s.mean() == pytest.approx(0.0, abs=1e-12)


def test_scores_need_a_year_and_ignore_later_rows() -> None:
    w = wide()
    assert scores(w, 200, ["STEADY", "JUMPY"]).empty  # under 252 sessions of history
    later = w.copy()
    later.iloc[281:] = later.iloc[281:] * 3
    pd.testing.assert_series_equal(scores(w, 280, list(w)), scores(later, 280, list(w)))


def test_rebalance_on_last_session_of_june_and_december() -> None:
    days = list(pd.bdate_range("2020-05-25", "2021-01-08").date)
    rows = rebalance_rows(days, date(2020, 1, 1), date(2021, 12, 31))
    assert [days[k] for k in rows] == [date(2020, 6, 30), date(2020, 12, 31)]


def test_backtest_costs_turnover_and_drift() -> None:
    days = pd.bdate_range("2021-01-01", periods=5).date
    closes = pd.DataFrame({"A": [100, 110, 120, 120, 120], "B": [100, 100, 100, 50, 50]}, index=days)
    picks = iter([["A", "B"], ["A"]])
    run = backtest(closes, lambda d: ["A", "B"], [0, 2], 4, lambda c, i, m: next(picks), cost_rate=0.01)
    p1, p2 = run.periods
    assert p1["turnover"] == pytest.approx(1 / 0.99) and p1["cost"] == pytest.approx(0.01)
    assert p1["return"] == pytest.approx(0.99 * 1.1 - 1)  # A +20%, B flat, after 1% cost
    # at row 2 the book is A 0.594, B 0.495; moving all to A trades 0.495 + 0.495
    assert p2["cost"] == pytest.approx(0.99 * 0.01 / 1.089)
    assert run.equity.iloc[-1] == pytest.approx(1.089 - 0.0099)
    assert max_drawdown(run.equity) <= 0 and np.isfinite(cagr(run.equity))


def test_top_n_and_all_members() -> None:
    w = wide()
    assert top_n(1)(w, 299, list(w)) == ["STEADY"]
    w.iloc[299, 2] = np.nan
    assert all_members(w, 299, ["STEADY", "DOWN", "GONE"]) == ["STEADY"]
