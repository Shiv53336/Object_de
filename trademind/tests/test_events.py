"""T24: event detectors (STRATEGIES Part F v1), one negative test per condition."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from trademind.services.market_data.source import normalize_bars
from trademind.services.market_data.synthetic import make_session
from trademind.services.strategy_engine.events import build_detectors
from trademind.services.strategy_engine.events.detectors import (
    OrbBreak,
    PrevDayBreak,
    RangeBreak,
    RetestBreak,
)
from trademind.shared.clock import session_grid
from trademind.shared.config import AppConfig
from trademind.shared.enums import Side

from .helpers import DAY, INDEX, STOCK, frames_for, view_at

PREV = date(2025, 9, 1)

Row = tuple[float, float, float, float]


def flat(p: float, n: int) -> list[Row]:
    return [(p, p, p, p)] * n


def minute_bars(
    cfg: AppConfig, rows: list[Row], day: date = DAY, skip: set[int] | None = None
) -> pd.DataFrame:
    """1-minute bars that aggregate to the given 5-minute OHLC rows from 09:15. Indexes in `skip`
    are left out (missing 5-minute bars)."""
    s = cfg.settings.session
    grid = session_grid(day, s.open, s.close, 1)
    out = []
    for k, (o, h, lo, c) in enumerate(rows):
        if skip and k in skip:
            continue
        g = grid[5 * k : 5 * k + 5]
        out += [
            (g[0], o, h, lo, o, 1000),
            (g[1], o, o, o, o, 1000),
            (g[2], o, o, o, o, 1000),
            (g[3], o, o, o, o, 1000),
            (g[4], o, max(o, c), min(o, c), c, 1000),
        ]
    return normalize_bars(pd.DataFrame(out, columns=["ts", "open", "high", "low", "close", "volume"]))


def frames(cfg: AppConfig, rows: list[Row], *, prev: bool = True, skip: set[int] | None = None, inst=STOCK):
    today = minute_bars(cfg, rows, skip=skip)
    parts = [make_session(PREV, [1000.0] * 375, cfg.settings.session), today] if prev else [today]
    return frames_for(pd.concat(parts, ignore_index=True), inst, cfg, DAY, {5})


def run(det, fr, until: str) -> list:
    """Feed every 5-minute bar up to `until` to a fresh day of `det`; all signals emitted."""
    det.on_day_start(DAY)
    out = []
    for t in fr.tf[5]["ts"]:
        hhmm = t.strftime("%H:%M")
        out += det.on_bar(view_at(fr, 5, hhmm))
        if hhmm == until:
            break
    return out


# opening range 09:15-09:29: high 1004, low 1000
OR_UP: list[Row] = [(1000, 1002, 1000, 1002), (1002, 1004, 1001, 1003), (1003, 1004, 1002, 1003.5)]
OR_DOWN: list[Row] = [(1004, 1004, 1002, 1002), (1002, 1003, 1000, 1001), (1001, 1002, 1000, 1000.5)]


# ---- registry ------------------------------------------------------------------------------


def test_detectors_are_not_tradable_strategies() -> None:
    from trademind.services.strategy_engine.registry import available

    assert {"orb_break", "range_break", "prev_day_break", "retest_break"}.isdisjoint(available())
    ids = [d.instance_id for d in build_detectors()]
    assert len(ids) == 8 and "retest_break@15minute" in ids


def test_detectors_are_stocks_only() -> None:
    for d in build_detectors():
        assert d.in_scope(STOCK) and not d.in_scope(INDEX)


# ---- F.1 orb_break -------------------------------------------------------------------------


def test_orb_break_long(cfg: AppConfig) -> None:
    fr = frames(cfg, OR_UP + [(1003.5, 1005.5, 1003.5, 1005)] + flat(1005, 5))
    (sig,) = run(OrbBreak("5minute"), fr, "09:55")
    assert sig.side == Side.LONG and sig.ts.strftime("%H:%M") == "09:30"
    assert sig.stop == 1000 and sig.target == pytest.approx(1005 + 2 * 5)
    assert sig.features["opening_dir"] == "up" and sig.features["or_high"] == 1004


def test_orb_break_short(cfg: AppConfig) -> None:
    fr = frames(cfg, OR_DOWN + [(1000.5, 1000.5, 998.5, 999)] + flat(999, 3))
    (sig,) = run(OrbBreak("5minute"), fr, "09:45")
    assert sig.side == Side.SHORT and sig.stop == 1004
    assert sig.target == pytest.approx(999 - 2 * 5)


def test_orb_break_both_sides_one_each(cfg: AppConfig) -> None:
    rows = OR_UP + [(1003.5, 1005.5, 1003.5, 1005), (1005, 1005, 1003, 1003)]
    rows += [(1003, 1003, 999, 999.5), (999.5, 1001, 999.5, 1001), (1001, 1001, 999, 999)]
    sigs = run(OrbBreak("5minute"), frames(cfg, rows), "09:50")
    assert [s.side for s in sigs] == [Side.LONG, Side.SHORT]
    assert sigs[1].ts.strftime("%H:%M") == "09:40"  # first close below, not the second


def test_orb_break_first_break_failing_risk_uses_up_the_side(cfg: AppConfig) -> None:
    # first close above at 09:30 is too far from the stop (> 1%); the second close above is not first
    rows = OR_UP + [(1003.5, 1016, 1003.5, 1015), (1015, 1015, 1003, 1003), (1003, 1006, 1003, 1005)]
    assert run(OrbBreak("5minute"), frames(cfg, rows), "09:40") == []


def test_orb_break_risk_too_small(cfg: AppConfig) -> None:
    tight = [(1000, 1000.6, 1000, 1000.5), (1000.5, 1000.8, 1000.3, 1000.6), (1000.6, 1000.8, 1000.5, 1000.7)]
    rows = tight + [(1000.7, 1001, 1000.7, 1001)]
    assert run(OrbBreak("5minute"), frames(cfg, rows), "09:30") == []


def test_orb_break_window_end(cfg: AppConfig) -> None:
    # first close above the range at 14:30 is outside the window
    rows = OR_UP + flat(1003, 60) + [(1003, 1005.5, 1003, 1005)]
    fr = frames(cfg, rows)
    assert fr.tf[5]["ts"].iloc[-1].strftime("%H:%M") == "14:30"
    assert run(OrbBreak("5minute"), fr, "14:30") == []


# ---- F.2 range_break -----------------------------------------------------------------------

B1: list[Row] = [
    (1000, 1005, 1000, 1005),
    (1005, 1010, 1004, 1008),
    (1008, 1009, 1003, 1004),
    (1004, 1007, 1002, 1006),
]
B2: list[Row] = [
    (1006, 1010, 1005, 1009),
    (1009, 1010, 1006, 1007),
    (1007, 1009, 1005, 1008),
    (1008, 1009, 1004, 1008),
]
B3: list[Row] = [
    (1008, 1010, 1008, 1009),
    (1009, 1010, 1007, 1009),
    (1009, 1010, 1008, 1009),
    (1009, 1010, 1008, 1009),
]
TRIG: Row = (1009, 1011.5, 1009, 1011)


def test_range_break_long(cfg: AppConfig) -> None:
    fr = frames(cfg, B1 + B2 + B3 + [TRIG])
    (sig,) = run(RangeBreak("5minute"), fr, "10:15")
    f = sig.features
    assert sig.side == Side.LONG and sig.ts.strftime("%H:%M") == "10:15"
    assert (f["range_1"], f["range_2"], f["range_3"]) == (10, 6, 3)
    assert f["pivot"] == 1010 and sig.stop == 1007
    assert sig.target == pytest.approx(1011 + 2 * 4)


def test_range_break_short(cfg: AppConfig) -> None:
    def mirror(rows: list[Row]) -> list[Row]:
        return [(2000 - o, 2000 - lo, 2000 - h, 2000 - c) for o, h, lo, c in rows]

    fr = frames(cfg, mirror(B1 + B2 + B3 + [TRIG]))
    (sig,) = run(RangeBreak("5minute"), fr, "10:15")
    assert sig.side == Side.SHORT and sig.stop == 2000 - 1007 and sig.features["pivot"] == 990


def test_range_break_needs_tightening(cfg: AppConfig) -> None:
    b3 = B3[:1] + [(1009, 1010, 1004, 1009)] + B3[2:]  # range_3 = 6 = range_2
    assert run(RangeBreak("5minute"), frames(cfg, B1 + B2 + b3 + [TRIG]), "10:15") == []


def test_range_break_last_block_at_most_half_the_first(cfg: AppConfig) -> None:
    b3 = B3[:1] + [(1009, 1010, 1004.5, 1009)] + B3[2:]  # 10 > 6 > 5.5, but 5.5 > 0.5 * 10
    assert run(RangeBreak("5minute"), frames(cfg, B1 + B2 + b3 + [TRIG]), "10:15") == []


def test_range_break_needs_close_beyond_pivot(cfg: AppConfig) -> None:
    assert run(RangeBreak("5minute"), frames(cfg, B1 + B2 + B3 + [(1009, 1011, 1009, 1010)]), "10:15") == []


def test_range_break_needs_every_consolidation_bar(cfg: AppConfig) -> None:
    assert run(RangeBreak("5minute"), frames(cfg, B1 + B2 + B3 + [TRIG], skip={5}), "10:15") == []


def test_range_break_risk_bounds(cfg: AppConfig) -> None:
    far = (1009, 1018, 1009, 1017.5)  # 10.5 from the stop: > 1%
    assert run(RangeBreak("5minute"), frames(cfg, B1 + B2 + B3 + [far]), "10:15") == []


# ---- F.3 prev_day_break --------------------------------------------------------------------
# previous session flat at 1000 with 0.05% wicks: high 1000.5, low 999.5

BELOW: list[Row] = [
    (998, 999, 997, 998),
    (998, 999, 996, 997),
    (997, 999, 996.5, 999),
    (999, 1000, 998, 999.5),
]


def test_prev_day_break_long(cfg: AppConfig) -> None:
    fr = frames(cfg, BELOW + [(999.5, 1003, 999.5, 1002.5)])
    (sig,) = run(PrevDayBreak("5minute"), fr, "09:35")
    assert sig.side == Side.LONG and sig.features["level"] == pytest.approx(1000.5)
    assert sig.stop == 996  # lowest low of the 3 bars before T


def test_prev_day_break_short(cfg: AppConfig) -> None:
    above = [
        (1001, 1002, 1000, 1001),
        (1001, 1003, 1000.5, 1002),
        (1002, 1002.5, 1000.2, 1001),
        (1001, 1001, 1000, 1000),
    ]
    (sig,) = run(PrevDayBreak("5minute"), frames(cfg, above + [(1000, 1000, 997, 998)]), "09:35")
    assert sig.side == Side.SHORT and sig.stop == 1003


def test_prev_day_break_gap_through_level_is_not_a_breakout(cfg: AppConfig) -> None:
    rows = [(1003, 1004, 1002, 1003)] + [(1003, 1003, 999, 999.5)] * 2 + [(999.5, 1002, 999.5, 1001.5)]
    assert run(PrevDayBreak("5minute"), frames(cfg, rows), "09:30") == []


def test_prev_day_break_first_close_before_window(cfg: AppConfig) -> None:
    rows = BELOW[:2] + [(997, 1002, 997, 1001.5), (1001.5, 1001.5, 998, 999), (999, 1003, 999, 1002.5)]
    assert run(PrevDayBreak("5minute"), frames(cfg, rows), "09:35") == []


def test_prev_day_break_needs_previous_session(cfg: AppConfig) -> None:
    assert (
        run(PrevDayBreak("5minute"), frames(cfg, BELOW + [(999.5, 1003, 999.5, 1002.5)], prev=False), "09:35")
        == []
    )


# ---- F.4 retest_break ----------------------------------------------------------------------

BREAK: Row = (1003.5, 1006.5, 1003.5, 1006)  # B at 09:30, level 1004


def retest(low: float = 1003, close: float = 1005) -> Row:
    return (1006, 1006.5, low, close)


def test_retest_break_long(cfg: AppConfig) -> None:
    fr = frames(cfg, OR_UP + [BREAK, (1006, 1007, 1005.5, 1006.5), retest()] + flat(1005, 3))
    (sig,) = run(RetestBreak("5minute"), fr, "09:50")
    f = sig.features
    assert sig.side == Side.LONG and sig.ts.strftime("%H:%M") == "09:40"
    assert sig.stop == 1003 and f["level"] == 1004 and f["bars_to_retest"] == 2
    assert sig.target == pytest.approx(1005 + 2 * 2)


def test_retest_break_short(cfg: AppConfig) -> None:
    rows = OR_DOWN + [(1000.5, 1000.5, 997.5, 998), (998, 1001, 998, 999)] + flat(999, 2)
    (sig,) = run(RetestBreak("5minute"), frames(cfg, rows), "09:45")
    assert sig.side == Side.SHORT and sig.stop == 1001 and sig.features["level"] == 1000


def test_retest_break_nothing_at_the_breakout_bar(cfg: AppConfig) -> None:
    assert run(RetestBreak("5minute"), frames(cfg, OR_UP + [BREAK]), "09:30") == []


def test_retest_break_cancelled_by_close_below_level(cfg: AppConfig) -> None:
    rows = OR_UP + [BREAK, (1006, 1006, 1003, 1003.5), retest()]
    assert run(RetestBreak("5minute"), frames(cfg, rows), "09:40") == []


def test_retest_break_too_late_after_breakout(cfg: AppConfig) -> None:
    rows = OR_UP + [BREAK] + [(1006, 1008, 1006, 1007)] * 6 + [retest()]
    assert run(RetestBreak("5minute"), frames(cfg, rows), "10:05") == []
    rows = OR_UP + [BREAK] + [(1006, 1008, 1006, 1007)] * 5 + [retest()]
    assert len(run(RetestBreak("5minute"), frames(cfg, rows), "10:00")) == 1


def test_retest_break_must_come_back_to_level(cfg: AppConfig) -> None:
    fr = frames(cfg, OR_UP + [BREAK, retest(low=1005.5, close=1006)])
    atr = view_at(fr, 5, "09:35").bar["atr14"]
    assert 1005.5 > 1004 + 0.25 * atr
    assert run(RetestBreak("5minute"), fr, "09:35") == []


def test_retest_break_must_hold_level(cfg: AppConfig) -> None:
    assert run(RetestBreak("5minute"), frames(cfg, OR_UP + [BREAK, retest(close=1004)]), "09:35") == []


def test_retest_break_risk_bounds_do_not_cancel(cfg: AppConfig) -> None:
    rows = OR_UP + [BREAK, retest(low=1003.9, close=1004.5), retest()]  # first: 0.06% risk
    (sig,) = run(RetestBreak("5minute"), frames(cfg, rows), "09:40")
    assert sig.ts.strftime("%H:%M") == "09:40" and sig.stop == 1003


def test_retest_break_one_event_per_side(cfg: AppConfig) -> None:
    rows = OR_UP + [BREAK, retest(), retest()]
    assert len(run(RetestBreak("5minute"), frames(cfg, rows), "09:40")) == 1


# ---- causality (PLAN 5.4) ------------------------------------------------------------------


@pytest.mark.parametrize(
    "det,rows,at",
    [
        (OrbBreak, OR_UP + [(1003.5, 1005.5, 1003.5, 1005)], "09:30"),
        (RangeBreak, B1 + B2 + B3 + [TRIG], "10:15"),
        (PrevDayBreak, BELOW + [(999.5, 1003, 999.5, 1002.5)], "09:35"),
        (RetestBreak, OR_UP + [BREAK, (1006, 1007, 1005.5, 1006.5), retest()], "09:40"),
    ],
)
def test_detector_ignores_later_bars(cfg: AppConfig, det, rows, at) -> None:
    a = run(det("5minute"), frames(cfg, rows), at)
    b = run(det("5minute"), frames(cfg, rows + [(900, 2000, 500, 700)] * 6), at)
    assert len(a) == 1 and [(s.side, s.stop, s.target, s.features) for s in a] == [
        (s.side, s.stop, s.target, s.features) for s in b
    ]


# ---- event build (T24 sections 2 to 4) -----------------------------------------------------

def _build(small_cfg, start, end, universe=None, detectors=None):
    from trademind.services.events.build import build_events, stock_instrument
    from trademind.services.instrument_registry.registry import build_instruments
    from trademind.services.market_data.synthetic import SyntheticSource
    from trademind.services.swing.universe import Stint, Universe

    s = small_cfg.settings
    inst = {**build_instruments(s), "CCC": stock_instrument("CCC")}
    src = SyntheticSource(11, inst, s.session, s.market_symbol)
    u = universe or Universe("test-u", (Stint("AAA", "AAA", date(2000, 1, 1), None),
                                        Stint("BBB", "BBB", date(2000, 1, 1), None),
                                        Stint("CCC", "CCC", date(2025, 9, 3), None)))
    return build_events(small_cfg, src, u, start, end, detectors or build_detectors())


@pytest.fixture(scope="module")
def built(small_cfg):
    return _build(small_cfg, date(2025, 9, 1), date(2025, 9, 5))


def test_build_events_rows_and_labels(built) -> None:
    from trademind.services.events.build import KEYS, LABELS
    df, rep = built
    assert len(df) > 20 and rep.sessions == 5
    assert set(KEYS) <= set(df.columns) and set(LABELS) <= set(df.columns)
    assert df["event_id"].is_unique
    done = df[df["approved"]]
    assert done["net_r"].notna().all()
    assert (done["win"] == (done["net_r"] > 0)).all()
    assert (done["gross_r"] - done["cost_r"] - done["net_r"]).abs().max() < 1e-9
    assert set(done["exit_reason"]) <= {"TARGET", "STOP", "SQUAREOFF"}
    assert df.loc[~df["approved"], "net_r"].isna().all()


def test_build_events_profile_never_limits(built) -> None:
    df, _ = built
    assert set(df["reject_reason"].dropna()) <= {"position_exists", "qty_too_small", "entry_through_stop"}


def test_build_events_only_members_that_day(built) -> None:
    df, rep = built
    ccc = df[df["symbol"] == "CCC"]
    assert len(ccc) and (ccc["ts"].dt.date >= date(2025, 9, 3)).all()
    assert rep.member_days == 2 * 5 + 3
    assert "NIFTY 50" not in set(df["symbol"])


def test_build_events_no_leaky_columns(built) -> None:
    df, _ = built
    for col in df.columns:
        assert not any(x in col for x in ("day_type", "day_range", "post_exit", "target_hit_after"))


def test_build_events_features_present(built) -> None:
    df, _ = built
    for col in ("f_trend_60m_agrees", "f_vwap_dist_atr", "f_or_rvol_rank", "f_cum_vol_rvol",
                "f_ret_since_open", "f_nifty_ret_since_open", "f_market_regime", "f_events_before"):
        assert col in df.columns
    assert df["f_minutes_since_open"].between(15, 315).all()


def test_build_events_refuses_holdout(small_cfg) -> None:
    from trademind.shared.exceptions import HoldoutAccessError
    with pytest.raises(HoldoutAccessError):
        _build(small_cfg, date(2026, 4, 1), date(2026, 5, 4))


def test_build_events_deterministic_and_causal(small_cfg, built) -> None:
    """Same events and features for the first days whether or not later days are loaded."""
    df, _ = built
    short, _ = _build(small_cfg, date(2025, 9, 1), date(2025, 9, 2))
    a = df[df["ts"].dt.date <= date(2025, 9, 2)].reset_index(drop=True)
    fcols = [c for c in a.columns if c.startswith("f_")] + ["event_id", "stop", "net_r"]
    pd.testing.assert_frame_equal(a[fcols], short[fcols], check_dtype=False)


# ---- download plan, quarters, files, summary -------------------------------------------------

def test_download_plan_member_spans_with_margin() -> None:
    from trademind.services.events.data import download_plan
    from trademind.services.swing.universe import Stint, Universe
    u = Universe("u", (
        Stint("OLD", "OLD", date(2010, 1, 1), date(2015, 6, 30)),          # left before 2016
        Stint("AAA", "AAA", date(2012, 1, 1), date(2018, 3, 28)),
        Stint("AAA", "AAA", date(2020, 3, 27), None),                       # rejoined
        Stint("GONE", None, date(2014, 1, 1), date(2019, 1, 1)),            # Kite has no data
        Stint("NEW", "NEW", date(2026, 9, 1), None),                        # joins after the end
    ))
    plan = download_plan(u, date(2016, 1, 1), date(2026, 4, 30), margin_days=60)
    assert plan == {"AAA": (date(2015, 11, 2), date(2026, 4, 30))}


def test_year_chunks_and_resume_check() -> None:
    from trademind.services.events.data import chunk_done, year_chunks
    assert year_chunks(date(2015, 11, 2), date(2017, 2, 1)) == [
        (date(2015, 11, 2), date(2015, 12, 31)), (date(2016, 1, 1), date(2016, 12, 31)),
        (date(2017, 1, 1), date(2017, 2, 1))]
    stored = [date(2016, 1, 4), date(2016, 6, 1), date(2016, 12, 30)]
    assert chunk_done(stored, date(2016, 1, 1), date(2016, 12, 31))
    assert not chunk_done(stored[:2], date(2016, 1, 1), date(2016, 12, 31))   # stopped mid-year
    assert not chunk_done([], date(2017, 1, 1), date(2017, 2, 1))


def test_quarters_clip_to_range() -> None:
    from trademind.services.events.store import quarters
    assert quarters(date(2016, 2, 10), date(2016, 7, 4)) == [
        ("2016-Q1", date(2016, 2, 10), date(2016, 3, 31)), ("2016-Q2", date(2016, 4, 1), date(2016, 6, 30)),
        ("2016-Q3", date(2016, 7, 1), date(2016, 7, 4))]
    assert [q[0] for q in quarters(date(2025, 11, 1), date(2026, 1, 5))] == ["2025-Q4", "2026-Q1"]


def test_chunk_files_and_summary(tmp_path, built) -> None:
    from trademind.services.events.store import read_events, read_meta, summary, write_chunk
    df, _ = built
    write_chunk(tmp_path, "2025-Q3", df, {"events": len(df)})
    (tmp_path / "2025-Q4.parquet").write_bytes(b"partial")          # no sidecar: not a finished chunk
    assert read_meta(tmp_path, "2025-Q3") == {"events": len(df)} and read_meta(tmp_path, "2025-Q4") is None
    back = read_events(tmp_path)
    assert len(back) == len(df) and back["net_r"].equals(df["net_r"])
    text = summary(back)
    assert "| orb_break | 5minute | 2025 |" in text and "mean net R" in text


def test_event_features_ignore_later_bars_in_the_day(cfg: AppConfig) -> None:
    """PLAN 5.4: features of an event at 09:40 equal those computed with the day cut at 09:45."""
    from trademind.services.events.features import cum_volume_rvol, event_features
    rows = OR_UP + [BREAK, (1006, 1007, 1005.5, 1006.5), retest()]

    def feats(extra_rows):
        fr = frames(cfg, rows + extra_rows)
        (sig,) = run(RetestBreak("5minute"), fr, "09:40")
        rec = {"side": str(sig.side), "timeframe": sig.timeframe, "ts": sig.ts, "stop": sig.stop,
               "features": sig.features}
        return event_features(rec, fr, None, None, cum_volume_rvol(fr.base, (9, 15)), 1, 0)

    cut = feats([])
    later = feats([(900, 2000, 500, 700)] * 10)
    assert cut == later
    assert cut["day_high_dist_atr"] is not None and cut["minutes_since_open"] == 30
