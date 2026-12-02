"""Unit tests for pure entry-point directional audit (intraday + daily, LONG + SHORT)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from trademind.services.learning.entry_audit import audit_daily_entries, audit_intraday_entries
from trademind.services.market_data.store import ParquetStore
from trademind.shared.clock import IST
from trademind.shared.exceptions import HoldoutAccessError


def _make_1m_bars(store: ParquetStore, sym: str, day: str, closes: list[float]) -> None:
    ts = pd.date_range(f"{day} 09:15", periods=len(closes), freq="1min", tz=IST)
    arr = np.asarray(closes, dtype=float)
    df = pd.DataFrame(
        {
            "ts": ts,
            "open": arr,
            "high": arr * 1.001,
            "low": arr * 0.999,
            "close": arr,
            "volume": 1000,
        }
    )
    store.write(sym, "1minute", df)


def test_audit_intraday_long_and_short_edge(tmp_path) -> None:
    store = ParquetStore(tmp_path / "bars")
    # 90 bars: flat until 09:30 (idx=15), then rallies +2% for LONG, and drops -2% next day for SHORT
    up = [100.0] * 15 + [100.0 + 0.05 * i for i in range(75)]
    dn = [100.0] * 15 + [100.0 - 0.05 * i for i in range(75)]
    _make_1m_bars(store, "AAA", "2025-09-01", up)
    _make_1m_bars(store, "AAA", "2025-09-02", dn)

    entries = pd.DataFrame(
        [
            {
                "symbol": "AAA",
                "entry_ts": pd.Timestamp("2025-09-01 09:30", tz=IST),
                "side": "LONG",
                "det": "good",
            },
            {
                "symbol": "AAA",
                "entry_ts": pd.Timestamp("2025-09-02 09:30", tz=IST),
                "side": "SHORT",
                "det": "good",
            },
            {
                "symbol": "AAA",
                "entry_ts": pd.Timestamp("2025-09-01 09:30", tz=IST),
                "side": "SHORT",
                "det": "bad",
            },
        ]
    )
    res = audit_intraday_entries(
        entries, store, date(2026, 5, 1), group_col="det", barrier_bps=50.0, window_minutes=30
    ).set_index("group")
    assert res.loc["good", "verdict"] == "ENTRY_HAS_EDGE"
    assert res.loc["good", "sym_50bps_win"] == pytest.approx(1.0)
    assert res.loc["good", "e_ratio"] > 5.0
    assert res.loc["bad", "verdict"] == "ENTRY_WRONG_SIDE"
    assert res.loc["bad", "sym_50bps_win"] == pytest.approx(0.0)


def test_audit_daily_entries_and_holdout_guard(tmp_path) -> None:
    store = ParquetStore(tmp_path / "bars")
    days = pd.bdate_range("2025-01-01", periods=60, tz=IST)
    # Uptrend: +0.5% per day after confirmation day 20
    px = 100.0 + np.arange(60) * 0.5
    df = pd.DataFrame(
        {
            "ts": days,
            "open": px,
            "high": px + 0.8,
            "low": px - 0.4,
            "close": px + 0.3,
            "volume": 10000,
        }
    )
    store.write("BBB", "day", df)

    good_df = pd.DataFrame([{"symbol": "BBB", "confirmed": days[20].date(), "side": "LONG"}])
    out = audit_daily_entries(good_df, store, date(2026, 5, 1), atr_mult=1.0, window_days=15)
    assert out.iloc[0]["verdict"] == "ENTRY_HAS_EDGE"
    assert out.iloc[0]["mean_10d_bps"] > 0

    bad_df = pd.DataFrame([{"symbol": "BBB", "confirmed": date(2026, 5, 4), "side": "LONG"}])
    with pytest.raises(HoldoutAccessError):
        audit_daily_entries(bad_df, store, date(2026, 5, 1))
