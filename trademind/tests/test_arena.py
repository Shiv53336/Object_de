"""T34: the closed loop: variants from the diagnosis, frozen, scanned side by side, scored (D53)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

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
