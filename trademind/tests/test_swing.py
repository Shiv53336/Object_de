"""Swing engine and swing_vcp (T18, PLAN 5.2a, STRATEGIES D.1), universe and ledger (T21)."""

from __future__ import annotations

import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

from trademind.database.journal import Journal
from trademind.services.learning.ledger import LEGACY_UNIVERSE, Hypothesis, ResearchLedger
from trademind.services.paper_broker.costs import compute_costs
from trademind.services.risk_engine.engine import RiskEngine
from trademind.services.strategy_engine.swing.base import SwingStrategy
from trademind.services.strategy_engine.swing.swing_vcp import SwingVcp, depths, zigzag
from trademind.services.swing.data import crosscheck, validate_daily
from trademind.services.swing.engine import SwingSimulator
from trademind.services.swing.features import FEATURES, DailyHistory, DailyView, daily_features
from trademind.services.swing.runner import run_swing_backtest
from trademind.services.swing.universe import Stint, Universe, parse_membership, size_problems
from trademind.shared.clock import IST
from trademind.shared.config import AppConfig
from trademind.shared.enums import ExitReason, Segment
from trademind.shared.exceptions import ConfigError, HoldoutAccessError
from trademind.shared.models import Signal

# ---- zigzag ---------------------------------------------------------------------------------------


def _hl(path: list[float]) -> tuple[np.ndarray, np.ndarray]:
    a = np.asarray(path, dtype=float)
    return a, a  # high == low: the path itself


def test_zigzag_counts_contractions_and_pivot() -> None:
    high, low = _hl([100, 90, 100, 95, 99, 97, 98])
    swings, pivot = zigzag(high, low, 0.03)
    assert swings == [(100.0, 90.0), (100.0, 95.0)]  # 97 is only 2% below 99: no third swing
    assert pivot == 99.0                              # still rising from the last trough
    assert depths(swings) == pytest.approx([10.0, 5.0])


def test_zigzag_no_contraction_and_unfinished_pullback() -> None:
    assert zigzag(*_hl([100, 99, 98.5, 99]), 0.03) == ([], 100.0)
    swings, pivot = zigzag(*_hl([100, 90, 100, 94]), 0.03)  # final pullback never turned up
    assert swings == [(100.0, 90.0), (100.0, 94.0)] and pivot == 100.0


def test_zigzag_starts_at_leftmost_maximum() -> None:
    swings, _ = zigzag(*_hl([100, 80, 100, 90, 95]), 0.03)
    assert swings[0] == (100.0, 80.0)


def test_zigzag_five_contractions() -> None:
    path = [100, 80, 100, 85, 100, 90, 100, 94, 100, 97, 100]
    swings, pivot = zigzag(*_hl(path), 0.025)
    assert len(swings) == 5 and pivot == 100.0


# ---- swing_vcp conditions on a hand-built view -------------------------------------------------------

T = 99  # the view's last row; the base window is rows 34..98


def _vcp_view(**over) -> DailyView:
    """A view where every D.1 condition holds: three contractions of about 10%, 6% and 3.5%."""
    n = T + 1
    legs = [(108, 97.2, 10), (97.2, 105, 10), (105, 98.7, 10), (98.7, 104, 10), (104, 100.36, 10),
            (100.36, 103, 15)]
    path = [100.0] * 34
    for a, b, k in legs:
        path += list(np.linspace(a, b, k, endpoint=False))
    assert len(path) == T
    close = np.array(path + [110.0])
    high, low = close * 1.002, close * 0.998
    high[T], low[T] = 110.5, 106.0
    volume = np.full(n, 1_000_000.0)
    volume[T - 10:T] = 500_000.0
    volume[T] = 2_000_000.0
    f = {"sma50": np.full(n, 100.0), "sma150": np.full(n, 95.0), "sma200": np.linspace(80, 90, n),
         "high_252": np.full(n, 112.0), "low_252": np.full(n, 80.0), "vol_sma50": np.full(n, 1_000_000.0)}
    arrays = {"open": close.copy(), "high": high, "low": low, "close": close, "volume": volume}
    for k, v in over.items():
        target = f if k in f else arrays
        target[k] = v(target[k].copy())
    dates = np.array(pd.bdate_range("2024-01-01", periods=n).date, dtype=object)
    return DailyView("AAA", dates, pd.Timestamp(dates[-1], tz=IST), arrays["open"], arrays["high"],
                     arrays["low"], arrays["close"], arrays["volume"], f)


def _set(i: int, x: float):
    def f(a: np.ndarray) -> np.ndarray:
        a[i] = x
        return a
    return f


def test_vcp_signals_on_a_clean_setup() -> None:
    sig = SwingVcp().on_close(_vcp_view())
    assert sig is not None and sig.stop == pytest.approx(min(_vcp_view().low[T - 9:]))
    assert sig.features["n_contractions"] == 3 and sig.timeframe == "day"
    assert sig.ts == _vcp_view().ts


@pytest.mark.parametrize("over,params", [
    ({"sma150": _set(T, 101.0)}, {}),                                 # 1: close > sma50 > sma150 > sma200
    ({"sma200": _set(T - 20, 95.0)}, {}),                             # 2: sma200 rising over 20 sessions
    ({"low_252": _set(T, 90.0)}, {}),                                 # 3: close >= 1.25 * low_252
    ({"high_252": _set(T, 150.0)}, {}),                               # 3: close >= 0.75 * high_252
    ({}, {"min_contractions": 4}),                                    # 4: number of contractions
    ({}, {"max_first_depth_pct": 5}),                                 # 5: first depth
    ({}, {"max_depth_ratio": 0.5}),                                   # 6: each contraction shallower
    ({}, {"max_last_depth_pct": 3}),                                  # 7: last depth
    ({"volume": lambda a: np.where(np.arange(len(a)) >= T - 10, 1_200_000.0, a)}, {}),  # 8: dry-up
])
def test_vcp_each_condition_blocks_alone(over, params) -> None:
    if "volume" in over:
        over = {"volume": lambda a, g=over["volume"]: _set(T, 2_000_000.0)(g(a))}
    assert SwingVcp(params).on_close(_vcp_view(**over)) is None


def test_vcp_trigger_needs_close_above_pivot_and_volume() -> None:
    assert SwingVcp().on_close(_vcp_view(close=_set(T, 103.1))) is None       # below the pivot
    assert SwingVcp().on_close(_vcp_view(volume=_set(T, 1_490_000.0))) is None  # 1.49x
    assert SwingVcp().on_close(_vcp_view(volume=_set(T, 1_500_000.0))) is not None


def test_vcp_risk_cap() -> None:
    v = _vcp_view()
    risk = (v.close[T] - float(np.min(v.low[T - 9:]))) / v.close[T] * 100
    assert SwingVcp({"max_risk_pct": risk}).on_close(v) is not None      # at the cap: taken
    assert SwingVcp({"max_risk_pct": risk - 0.01}).on_close(v) is None   # just over it: skipped


def test_vcp_exit_marks() -> None:
    v = _vcp_view(close=_set(T, 99.0))           # below sma50 = 100
    s = SwingVcp()
    assert s.exit_mark(v, 1) is None              # not checked on the entry day
    assert s.exit_mark(v, 2) == ExitReason.RULE
    above = _vcp_view()
    assert s.exit_mark(above, 39) is None and s.exit_mark(above, 40) == ExitReason.TIME
    assert s.exit_mark(v, 40) == ExitReason.RULE  # both apply: RULE


# ---- features ---------------------------------------------------------------------------------------


def _daily(closes, opens=None, highs=None, lows=None, volume=1000, start="2024-01-01") -> pd.DataFrame:
    c = np.asarray(closes, dtype=float)
    o = np.asarray(opens if opens is not None else c, dtype=float)
    h = np.asarray(highs if highs is not None else np.maximum(o, c), dtype=float)
    lo = np.asarray(lows if lows is not None else np.minimum(o, c), dtype=float)
    days = pd.bdate_range(start, periods=len(c))
    return pd.DataFrame({"ts": [pd.Timestamp(d, tz=IST) for d in days], "open": o, "high": h, "low": lo,
                         "close": c, "volume": np.full(len(c), volume, dtype=np.int64)})


def test_daily_features_are_causal() -> None:
    rng = np.random.default_rng(3)
    base = _daily(100 + np.cumsum(rng.normal(0, 1, 400)))
    changed = base.copy()
    changed.loc[300:, ["open", "high", "low", "close"]] *= 3
    changed.loc[300:, "volume"] *= 7
    a, b = daily_features(base), daily_features(changed)
    for k in FEATURES:
        np.testing.assert_array_equal(a[k].to_numpy()[:300], b[k].to_numpy()[:300])


def test_daily_features_need_full_windows() -> None:
    f = daily_features(_daily(np.arange(1, 260, dtype=float)))
    assert math.isnan(f["sma50"][48]) and f["sma50"][49] == pytest.approx(25.5)
    assert math.isnan(f["high_252"][250]) and f["high_252"][251] == 252.0


# ---- simulator ----------------------------------------------------------------------------------------


class _Scripted(SwingStrategy):
    """Signals on given days with a given stop; marks exits on given days."""

    id = "scripted"
    version = "1"

    def __init__(self, entries: dict[date, float], marks: dict[date, ExitReason] | None = None) -> None:
        super().__init__({})
        self.entries, self.marks = entries, marks or {}

    def on_close(self, view: DailyView) -> Signal | None:
        stop = self.entries.get(view.day)
        return None if stop is None else self.signal(view, stop, "scripted", {})

    def exit_mark(self, view: DailyView, held_days: int) -> ExitReason | None:
        return self.marks.get(view.day)


D = [d.date() for d in pd.bdate_range("2024-01-01", periods=10)]


def _sim(cfg: AppConfig, bars: dict[str, pd.DataFrame], strat: SwingStrategy, members=None,
         risk=None) -> SwingSimulator:
    hist = {s: DailyHistory(s, b) for s, b in bars.items()}
    stints = members or tuple(Stint(s, s, date.min, None) for s in bars)
    r = risk or cfg.settings.swing.risk
    return SwingSimulator([strat], hist, Universe("test", tuple(stints)), RiskEngine(r.as_risk_config()),
                          cfg.costs, "run00001xyz")


SLIP = 5 / 10_000


def test_entry_next_open_then_intraday_stop(cfg: AppConfig) -> None:
    #          d0   d1   d2   d3
    bars = _daily([100, 104, 103, 99], opens=[100, 102, 104, 101], lows=[99, 101, 102, 94])
    res = _sim(cfg, {"AAA": bars}, _Scripted({D[0]: 95.0})).run(D[:4])
    (t,) = res.trades
    assert t.entry_price == pytest.approx(102 * (1 + SLIP)) and t.entry_ts.date() == D[1]
    assert t.exit_reason == ExitReason.STOP and t.exit_ts.date() == D[3]
    assert t.exit_price == pytest.approx(95 * (1 - SLIP)) and t.exit_ts.hour == 15
    assert t.qty == math.floor(1000 / (100 - 95))          # sized on the signal close


def test_gap_below_stop_exits_at_open(cfg: AppConfig) -> None:
    bars = _daily([100, 104, 90], opens=[100, 102, 92], lows=[99, 101, 89])
    (t,) = _sim(cfg, {"AAA": bars}, _Scripted({D[0]: 95.0})).run(D[:3]).trades
    assert t.exit_reason == ExitReason.STOP and t.exit_price == pytest.approx(92 * (1 - SLIP))
    assert t.exit_ts.hour == 9


def test_entry_cancelled_when_open_through_stop(cfg: AppConfig) -> None:
    bars = _daily([100, 94, 95], opens=[100, 94, 95])
    res = _sim(cfg, {"AAA": bars}, _Scripted({D[0]: 95.0})).run(D[:3])
    assert not res.trades
    (rec,) = res.signals
    assert rec["approved"] is False and rec["reject_reason"] == "entry_through_stop"


def test_stop_applies_on_the_entry_day(cfg: AppConfig) -> None:
    bars = _daily([100, 101], opens=[100, 102], lows=[99, 94])
    (t,) = _sim(cfg, {"AAA": bars}, _Scripted({D[0]: 95.0})).run(D[:2]).trades
    assert t.exit_reason == ExitReason.STOP and t.entry_ts.date() == t.exit_ts.date() == D[1]


def test_marked_exit_at_next_open_and_stop_wins_same_open(cfg: AppConfig) -> None:
    bars = _daily([100, 104, 106, 107], opens=[100, 102, 105, 108])
    (t,) = _sim(cfg, {"AAA": bars}, _Scripted({D[0]: 95.0}, {D[2]: ExitReason.RULE})).run(D[:4]).trades
    assert t.exit_reason == ExitReason.RULE and t.exit_ts.date() == D[3]
    assert t.exit_price == pytest.approx(108 * (1 - SLIP))
    gap = _daily([100, 104, 106, 90], opens=[100, 102, 105, 90])
    (t2,) = _sim(cfg, {"AAA": gap}, _Scripted({D[0]: 95.0}, {D[2]: ExitReason.RULE})).run(D[:4]).trades
    assert t2.exit_reason == ExitReason.STOP


def test_period_end_closes_at_last_close(cfg: AppConfig) -> None:
    bars = _daily([100, 104, 106], opens=[100, 102, 105])
    (t,) = _sim(cfg, {"AAA": bars}, _Scripted({D[0]: 95.0})).run(D[:3]).trades
    assert t.exit_reason == ExitReason.PERIOD_END and t.exit_price == pytest.approx(106 * (1 - SLIP))
    assert t.context["holding_days"] == 2


def test_costs_are_delivery_with_dp(cfg: AppConfig) -> None:
    bars = _daily([100, 104, 106], opens=[100, 102, 105])
    (t,) = _sim(cfg, {"AAA": bars}, _Scripted({D[0]: 95.0})).run(D[:3]).trades
    want = compute_costs(Segment.EQ_DELIVERY, t.entry_price * t.qty, t.exit_price * t.qty, cfg.costs)
    assert t.costs == pytest.approx(want.total) and want.dp == pytest.approx(15.93)
    assert t.r_multiple == pytest.approx(t.net_pnl / (t.qty * (t.entry_price - 95.0)))


def test_one_position_per_symbol_and_portfolio_cap(cfg: AppConfig) -> None:
    flat = _daily([100] * 4, lows=[99] * 4)
    res = _sim(cfg, {"AAA": flat}, _Scripted({D[0]: 95.0, D[1]: 95.0})).run(D[:4])
    assert [r["reject_reason"] for r in res.signals] == [None, "position_exists"]
    syms = {f"S{i}": flat for i in range(7)}
    res = _sim(cfg, syms, _Scripted({D[0]: 95.0})).run(D[:3])
    reasons = [r["reject_reason"] for r in res.signals]
    assert reasons.count(None) == 3 and reasons.count("max_trades_per_day") == 4  # 3 new entries a day


def test_only_members_signal_and_leavers_keep_positions(cfg: AppConfig) -> None:
    flat = _daily([100, 101, 102, 103, 99], opens=[100, 101, 102, 103, 104], lows=[99, 100, 101, 102, 94])
    members = (Stint("AAA", "AAA", date.min, D[0]), Stint("BBB", "BBB", D[2], None))
    strat = _Scripted({D[0]: 95.0, D[1]: 95.0})
    res = _sim(cfg, {"AAA": flat, "BBB": flat}, strat, members=members).run(D[:5])
    assert [(r["symbol"], r["ts"].date()) for r in res.signals] == [("AAA", D[0])]  # BBB joins on D2
    (t,) = res.trades
    assert t.symbol == "AAA" and t.exit_reason == ExitReason.STOP and t.exit_ts.date() == D[4]


def test_simulation_is_deterministic(cfg: AppConfig) -> None:
    rng = np.random.default_rng(5)
    bars = {f"S{i}": _daily(100 + np.cumsum(rng.normal(0.1, 1, 10))) for i in range(5)}
    strat_entries = {D[0]: 90.0, D[3]: 90.0}
    a = _sim(cfg, bars, _Scripted(strat_entries)).run(D)
    b = _sim(cfg, bars, _Scripted(strat_entries)).run(D)
    assert [(t.symbol, t.exit_price, t.r_multiple) for t in a.trades] == \
        [(t.symbol, t.exit_price, t.r_multiple) for t in b.trades]


# ---- runner: holdout boundary, ledger universe ---------------------------------------------------------


class _Recording:
    def __init__(self, bars: dict[str, pd.DataFrame]) -> None:
        self.bars, self.asked = bars, []

    def get_bars(self, symbol: str, interval: str, start: date, end: date) -> pd.DataFrame:
        self.asked.append((symbol, interval, start, end))
        b = self.bars.get(symbol)
        if b is None:
            return b if b is not None else _daily([])
        d = b["ts"].dt.date
        return b[(d >= start) & (d <= end)].reset_index(drop=True)


def test_research_run_never_reads_the_holdout(cfg: AppConfig, tmp_path) -> None:
    bars = {s: _daily(100 + np.arange(700) * 0.01, start="2024-01-01") for s in ("NIFTY 50", "RELIANCE")}
    src = _Recording(bars)
    j = Journal(f"sqlite:///{tmp_path / 'j.sqlite'}")
    start, end = date(2025, 5, 1), date(2026, 4, 30)
    run_id = run_swing_backtest(cfg, src, start, end, j, source_name="parquet",
                                strategies=[_Scripted({})])
    assert max(a[3] for a in src.asked) < cfg.settings.validation.holdout_start
    assert {a[1] for a in src.asked} == {"day"}
    assert j.get_run(run_id)["status"] == "done"
    with pytest.raises(HoldoutAccessError):
        run_swing_backtest(cfg, src, start, date(2026, 5, 4), j, strategies=[_Scripted({})])


def test_open_position_closed_with_period_end_at_research_end(cfg: AppConfig, tmp_path) -> None:
    n = 700
    bars = {s: _daily(100 + np.arange(n) * 0.01, start="2024-01-01") for s in ("NIFTY 50", "RELIANCE")}
    j = Journal(f"sqlite:///{tmp_path / 'j.sqlite'}")
    run_id = run_swing_backtest(cfg, _Recording(bars), date(2026, 4, 1), date(2026, 4, 30), j,
                                strategies=[_Scripted({date(2026, 4, 1): 90.0})])
    t = j.read_trades(run_id)
    assert list(t["exit_reason"]) == ["PERIOD_END"]
    assert t["exit_ts"].iloc[0].tz_convert(IST).date() == date(2026, 4, 30)


def test_ledger_keys_include_universe_and_read_old_lines() -> None:
    old = Hypothesis("orb_momentum", "1", "5minute", "abc")
    assert old.universe == LEGACY_UNIVERSE and old.key.endswith("|config-12")
    assert Hypothesis("swing_vcp", "1", "day", "abc", "u@1").key != Hypothesis("swing_vcp", "1", "day", "abc",
                                                                                "u@2").key


def test_legacy_ledger_lines_read_as_config_12(tmp_path) -> None:
    led = ResearchLedger(tmp_path)
    (tmp_path / "hypotheses.jsonl").write_text(
        '{"key": "orb_momentum|1|5minute|abc", "strategy_id": "orb_momentum", "version": "1", '
        '"timeframe": "5minute", "params_hash": "abc"}\n', encoding="utf-8")
    (row,) = led.hypotheses()
    assert row["universe"] == "config-12" and row["key"] == "orb_momentum|1|5minute|abc|config-12"
    h = Hypothesis("orb_momentum", "1", "5minute", "abc")
    assert not led.record_hypothesis(h, run_id="r", period_start=date(2025, 1, 1),
                                     period_end=date(2025, 2, 1), source="parquet")
    assert led.record_hypothesis(Hypothesis("orb_momentum", "1", "5minute", "abc", "other@x"), run_id="r",
                                 period_start=date(2025, 1, 1), period_end=date(2025, 2, 1),
                                 source="parquet")
    assert led.distinct_hypotheses() == 2


# ---- universe -----------------------------------------------------------------------------------------


def _membership(tmp_path, rows: str):
    p = tmp_path / "m.csv"
    p.write_text("symbol,kite_symbol,from,to,note\n" + rows, encoding="utf-8")
    return p


def test_membership_stints_inclusive_and_dead_symbols(tmp_path) -> None:
    stints = parse_membership(_membership(tmp_path, "AAA,AAA,2020-01-01,2020-06-30,\n"
                                                    "HDFC,,2020-01-01,2020-03-31,merged\n"))
    u = Universe("u", stints)
    assert u.members_on(date(2020, 6, 30)) == {"AAA"} and u.members_on(date(2020, 7, 1)) == frozenset()
    assert u.members_on(date(2020, 3, 31)) == {"AAA", "HDFC"}
    assert u.tradable_on(date(2020, 3, 31)) == {"AAA"} and u.data_symbols() == ["AAA"]


def test_membership_rejects_overlaps_and_bad_rows(tmp_path) -> None:
    with pytest.raises(ConfigError, match="overlapping"):
        parse_membership(_membership(tmp_path, "AAA,AAA,2020-01-01,2020-06-30,\nAAA,AAA,2020-06-30,,\n"))
    with pytest.raises(ConfigError, match="before"):
        parse_membership(_membership(tmp_path, "AAA,AAA,2020-06-01,2020-01-01,\n"))


def test_member_count_tolerance_near_changes(tmp_path) -> None:
    days = [d.date() for d in pd.bdate_range("2020-01-01", periods=30)]
    rows = "".join(f"S{i},S{i},2020-01-01,,\n" for i in range(3))
    rows += f"X,X,{days[10]},,\n"                                 # a 4th member from day 10
    u = Universe("u", parse_membership(_membership(tmp_path, rows)))
    assert size_problems(u, days, 3, 1, 5)[:1] == [f"{days[16]}: 4 members (expected 3)"]
    assert size_problems(u, days, 3, 1, 30) == []


# ---- daily data checks ----------------------------------------------------------------------------------


def test_validate_daily_flags_jumps_and_missing_days() -> None:
    df = _daily([100, 101, 50], opens=[100, 101, 50])
    probs = validate_daily(df, sessions=[d.date() for d in pd.bdate_range("2024-01-01", periods=4)])
    assert any(p.startswith("jump on 2024-01-03") for p in probs)
    gap = _daily([100, 101, 102]).drop(index=1)
    sessions = [d.date() for d in pd.bdate_range("2024-01-01", periods=3)]
    assert any(p.startswith("info: 1 sessions missing") for p in validate_daily(gap, sessions))


def test_crosscheck_day_against_minutes() -> None:
    day = _daily([101], opens=[100], highs=[102], lows=[99], volume=330)
    stamps = pd.DatetimeIndex([pd.Timestamp(f"2024-01-01 {t}", tz=IST) for t in ("09:15", "12:00", "15:29")])
    minutes = pd.DataFrame({"ts": stamps, "open": [100, 100.5, 101.5], "high": [101, 102, 101.8],
                            "low": [99, 100, 101], "close": [100.5, 101.5, 101.2], "volume": [100, 100, 100]})
    assert crosscheck(day, minutes) == ["info: day volume above the 1-minute sum by 10.0% (median)",
                                        "info: close differs on 1 of 1 days (official close vs last trade)"]
    assert crosscheck(day, minutes.assign(high=[101, 102.5, 101.8]))[0] == "2024-01-01: high"
    low_vol = crosscheck(day, minutes.assign(volume=[200, 100, 100]))
    assert low_vol[0] == "2024-01-01: day volume 330 below the 1-minute sum 400"
    short = minutes.assign(ts=stamps - pd.Timedelta(minutes=15))   # session ends 15:14: skipped
    assert crosscheck(day, short) == ["info: no complete days in common"]
