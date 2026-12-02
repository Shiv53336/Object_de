"""T34: the closed loop: variants from the diagnosis, frozen, scanned side by side, scored (D53)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from trademind.services.learning import arena
from trademind.services.learning.diagnose import Diagnosis
from trademind.services.patterns import paper as fp
from trademind.shared.config import load_config

from .test_patterns import _random_daily

TODAY = date(2026, 12, 2)


def diag(**kw) -> Diagnosis:
    base = {
        "name": "base",
        "n": 1000,
        "win_rate": 0.44,
        "net_r": 0.0,
        "gross_r": 0.07,
        "cost_r": 0.06,
        "trap": 0.30,
        "giveback": 0.05,
        "reach_1r": 0.4,
        "reach_2r": 0.19,
        "time_exit": 0.36,
        "up_r": -0.02,
        "down_r": 0.13,
    }
    return Diagnosis(**{**base, **kw})


def test_variants_follow_the_diagnosis() -> None:
    names = [v.name for v in arena.generate(diag(), TODAY)]
    assert names == [
        "control",
        "entry",
        "market_down",
        "entry+market_down",
        "entry+target1.5",
        "entry+hold40",
    ]
    assert all(v.created == "2026-12-02" for v in arena.generate(diag(), TODAY))
    quiet = arena.generate(diag(trap=0.1, up_r=0.0, down_r=0.0, reach_2r=0.5), TODAY)
    assert [v.name for v in quiet] == ["control"]


def test_existing_variants_stay_frozen() -> None:
    old = arena.generate(diag(), date(2026, 12, 2))
    new = arena.generate(diag(), date(2027, 1, 5)) + [
        arena.Variant("hold40", max_hold=40, created="2027-01-05")
    ]
    merged = arena.merge(old, new)
    assert [v.created for v in merged[:-1]] == ["2026-12-02"] * len(old)
    assert merged[-1].name == "hold40" and len(merged) == len(old) + 1


def test_entry_variant_matches_the_d50_paper_rule() -> None:
    cfg = load_config("config")
    d = _random_daily(n=1200, seed=11)
    since = d["ts"].dt.date.iloc[400]
    v = [arena.Variant("entry", arena.STRONG_CLOSE, arena.WIDE_STOP, created="2000-01-01")]
    a = pd.DataFrame(arena.scan(d, "X", cfg, since, v, lambda _d: True))
    b = pd.DataFrame(fp.scan(d, "X", cfg, since))
    ta = a[a["status"].isin(["open", "closed"])].reset_index(drop=True)
    tb = b[b["status"].isin(["open", "closed"])].reset_index(drop=True)
    assert len(ta) == len(tb) > 0 and np.allclose(ta["net_r"], tb["net_r"])


def test_market_filter_and_nearer_target() -> None:
    cfg = load_config("config")
    d = _random_daily(n=1200, seed=11)
    since = d["ts"].dt.date.iloc[400]
    vs = [arena.Variant("control"), arena.Variant("down", market="down"), arena.Variant("t15", target_r=1.5)]
    t = pd.DataFrame(arena.scan(d, "X", cfg, since, vs, lambda day: day.month % 2 == 0))
    down = t[t["variant"] == "down"]
    taken = down[down["status"].isin(["open", "closed"])]
    assert (pd.to_datetime(taken["confirmed"]).dt.month % 2 == 1).all()
    assert (down.loc[down["why"] == "market filter", "confirmed"].map(lambda x: x.month % 2) == 0).all()
    t15 = t[(t["variant"] == "t15") & (t["exit_reason"] == "TARGET")]
    assert ((t15["target"] - t15["entry"]) / (t15["entry"] - t15["stop"])).round(6).eq(1.5).all()


def test_counted_and_scoreboard_statuses() -> None:
    vs = [
        arena.Variant("control", created="2026-12-02"),
        arena.Variant("a", created="2026-12-02"),
        arena.Variant("b", created="2026-12-02"),
        arena.Variant("c", created="2027-01-01"),
    ]
    days = pd.bdate_range("2026-12-02", periods=120).date
    rows = []
    for k, d in enumerate(days):
        rows += [
            {"variant": "control", "confirmed": d, "status": "closed", "net_r": -0.1},
            {"variant": "a", "confirmed": d, "status": "closed", "net_r": 1.0 if k % 2 else 0.2},
            {"variant": "b", "confirmed": d, "status": "closed", "net_r": -0.5 if k % 2 else 0.3},
            {"variant": "c", "confirmed": d, "status": "closed", "net_r": 0.5},
        ]
    t = arena.counted(pd.DataFrame(rows), vs)
    assert t[t["variant"] == "c"]["confirmed"].min() >= date(2027, 1, 1)
    sb = arena.scoreboard(t, vs, k=27, resamples=2000, seed=7).set_index("variant")
    assert sb.loc["control", "status"] == "control"
    assert sb.loc["a", "status"] == "owner review"
    assert sb.loc["b", "status"] == "retired"
    assert sb.loc["c", "status"].startswith("collecting")


def test_evolve_generates_children_from_top_parent() -> None:
    base = diag()
    round1 = arena.generate(base, TODAY)
    days = pd.bdate_range("2026-12-02", periods=30).date
    rows = []
    for i, d in enumerate(days):
        # Parent `entry` has givebacks and small moves, outperforming `control`
        rows.append(
            {
                "variant": "control",
                "confirmed": d,
                "status": "closed",
                "net_r": -0.1,
                "gross_r": -0.04,
                "cost_r": 0.06,
                "mfe_r": 0.4,
                "exit_reason": "STOP",
            }
        )
        rows.append(
            {
                "variant": "entry",
                "confirmed": d,
                "status": "closed",
                "net_r": 1.2 if i % 2 == 0 else -1.05,
                "gross_r": 1.26 if i % 2 == 0 else -0.99,
                "cost_r": 0.06,
                "mfe_r": 1.3 if i % 2 == 1 else 0.9,
                "exit_reason": "STOP" if i % 2 == 1 else "TIME",
            }
        )
    round2 = arena.evolve(round1, pd.DataFrame(rows), base, date(2027, 1, 15), max_new=3)
    assert len(round2) == len(round1) + 3
    children = [v for v in round2 if v.generation == 1]
    assert len(children) == 3
    assert all(v.parent == "entry" and v.created == "2027-01-15" for v in children)
    assert [v.created for v in round2[: len(round1)]] == ["2026-12-02"] * len(round1)


def test_causal_breakeven_and_trailing_stop() -> None:
    cfg = load_config("config")
    # Hand-built bars: entry at open=100, stop=90 (1R=10).
    # Bar 1 closes at 112 (+1.2R -> arms breakeven_at_r=1.0 for bar 2+).
    # Bar 2 dips to 95 (above original stop 90, below breakeven ~100.35) -> exits near BE!
    o = np.array([98.0, 100.0, 111.0, 110.0])
    h = np.array([101.0, 113.0, 112.0, 111.0])
    lo = np.array([97.0, 99.0, 95.0, 96.0])
    c = np.array([100.0, 112.0, 96.0, 98.0])
    a = np.array([2.0, 2.0, 2.0, 2.0])
    slip = 0.0
    v_static = arena.Variant("static", target_r=2.0, max_hold=10)
    v_be = arena.Variant("be1", target_r=2.0, max_hold=10, breakeven_at_r=1.0)
    v_tr = arena.Variant("trail", target_r=0.0, max_hold=10, trail_atr_mult=2.0)

    r_static = arena.simulate_variant(o, h, lo, c, a, 1, 90.0, v_static, slip, cfg)
    r_be = arena.simulate_variant(o, h, lo, c, a, 1, 90.0, v_be, slip, cfg)
    r_tr = arena.simulate_variant(o, h, lo, c, a, 1, 90.0, v_tr, slip, cfg)
    assert r_static is not None and r_static["exit_reason"] == "PERIOD_END"
    assert r_be is not None and r_be["exit_reason"] == "STOP" and r_be["exit"] > 100.0
    # Trail after bar 1 close=112 with ATR=2, mult=2 -> stop=108 -> bar 2 open=111, low=95 hits 108!
    assert r_tr is not None and r_tr["exit_reason"] == "STOP" and r_tr["exit"] == pytest.approx(108.0)


def test_stock_trend_filter_in_scan() -> None:
    cfg = load_config("config")
    d = _random_daily(n=600, seed=19)
    since = d["ts"].dt.date.iloc[250]
    vs = [arena.Variant("up_only", stock_trend="up")]
    rows = pd.DataFrame(
        arena.scan(d, "X", cfg, since, vs, lambda _day: True, stock_up=lambda day: day.day % 2 == 0)
    )
    taken = rows[rows["status"].isin(["open", "closed"])]
    assert len(taken) > 0
    assert (pd.to_datetime(taken["confirmed"]).dt.day % 2 == 0).all()
    assert (rows.loc[rows["why"] == "stock trend filter", "confirmed"].map(lambda x: x.day % 2) == 1).all()
