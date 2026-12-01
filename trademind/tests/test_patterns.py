"""T26 step 1: swing points on daily bars."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from trademind.services.patterns.chart import chart_svg, page
from trademind.services.patterns.swings import atr, find_swings, swings_frame


def bars(closes: list[float], wick: float = 0.5) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    c = np.asarray(closes, dtype=float)
    return c + wick, c - wick, c


def path(*legs: tuple[float, int], start: float = 100.0) -> list[float]:
    """Straight legs: (target price, number of bars)."""
    out = [start]
    for target, n in legs:
        out += list(np.linspace(out[-1], target, n + 1)[1:])
    return out


def test_atr_needs_full_window() -> None:
    h, lo, c = bars([100.0] * 20)
    a = atr(h, lo, c)
    assert np.isnan(a[:13]).all() and a[13] == 1.0


def test_swings_alternate_and_label() -> None:
    # flat warmup (ATR 1, threshold 2), then up to 110, down to 104, up to 115, down to 108, up to 112
    closes = [100.0] * 15 + path((110, 10), (104, 6), (115, 11), (108, 7), (112, 4))[1:]
    piv = find_swings(*bars(closes))
    kinds = [p.kind for p in piv]
    assert all(a != b for a, b in zip(kinds, kinds[1:], strict=False))
    highs = [p for p in piv if p.kind == "H"]
    assert [round(p.price, 1) for p in highs][:2] == [110.5, 115.5]
    assert [p.label for p in highs][:2] == ["", "HH"]
    lows = [p for p in piv if p.kind == "L"]
    assert lows[-1].label == "HL" and round(lows[-1].price, 1) == 107.5


def test_small_wiggles_are_not_swings() -> None:
    # a stock that always wiggles by 1.5 (bar ranges 2.5): every move is under 2 x ATR
    closes = [100 + 1.5 * (k % 2) for k in range(60)]
    assert find_swings(*bars(closes)) == []


def test_threshold_scales_with_atr() -> None:
    # the same 6-point swings: real swings on a calm stock, noise on a stock with 4-point bars
    closes = [100.0] * 15 + path((106, 6), (100, 6), (106, 6), (100, 6))[1:]
    assert len(find_swings(*bars(closes, wick=0.5))) >= 3
    assert find_swings(*bars(closes, wick=4.0)) == []


def test_pivot_confirmed_after_its_extreme() -> None:
    closes = [100.0] * 15 + path((110, 10), (100, 10))[1:]
    (low0, high1, *_rest) = find_swings(*bars(closes)) + [None]
    assert high1.kind == "H" and high1.confirmed > high1.i
    h, lo, c = bars(closes)
    assert h[high1.i] - lo[high1.confirmed] >= 2 * atr(h, lo, c)[high1.confirmed]
    assert h[high1.i] - lo[high1.confirmed - 1] < 2 * atr(h, lo, c)[high1.confirmed - 1]


def test_swings_ignore_later_bars() -> None:
    """PLAN 5.4: pivots confirmed by bar i are the same whether or not later bars exist."""
    rng = np.random.default_rng(3)
    c = 100 + np.cumsum(rng.normal(0, 1.5, 600))
    h, lo = c + rng.uniform(0.2, 1.5, 600), c - rng.uniform(0.2, 1.5, 600)
    full = find_swings(h, lo, c)
    assert len(full) > 20
    for i in (100, 250, 431, 599):
        cut = find_swings(h[: i + 1], lo[: i + 1], c[: i + 1])
        assert cut == [p for p in full if p.confirmed <= i]


def test_swings_frame_and_chart() -> None:
    closes = [100.0] * 15 + path((110, 10), (104, 6), (115, 11), (108, 7))[1:]
    h, lo, c = bars(closes)
    df = pd.DataFrame({"ts": pd.bdate_range("2024-01-01", periods=len(c), tz="Asia/Kolkata"),
                       "open": c, "high": h, "low": lo, "close": c})
    sw = swings_frame(df)
    assert list(sw.columns[:5]) == ["kind", "date", "price", "label", "confirmed"]
    assert (sw["confirmed"] > sw["date"]).all()
    svg = chart_svg(df, find_swings(h, lo, c), "TEST <1>")
    assert svg.count("<circle") == len(sw) and "TEST &lt;1&gt;" in svg
    assert "<!doctype html>" in page("t", [svg], "note")


# ---- step 2: words and the fixed measuring rule (D40) ---------------------------------------

from trademind.services.patterns.swings import Pivot  # noqa: E402
from trademind.services.patterns.words import (  # noqa: E402
    Rule,
    letters,
    simulate,
    size_class,
    symbol_events,
    word_summary,
    word_svg,
)


def ohlc(rows):
    a = np.asarray(rows, dtype=float)
    return a[:, 0], a[:, 1], a[:, 2], a[:, 3]


def test_size_classes() -> None:
    assert [size_class(m, 1.0) for m in (2.5, 3.99, 4.0, 7.0, 7.01, 12)] == [1, 1, 2, 2, 3, 3]


def test_letters_need_labels_and_atr() -> None:
    piv = [Pivot("L", 1, 100, 3, ""), Pivot("H", 5, 110, 7, ""), Pivot("L", 8, 104, 10, "HL"),
           Pivot("H", 12, 112, 14, "HH")]
    a = np.full(20, 2.0)
    assert letters(piv, a) == [None, None, "HL1", "HH2"]   # 6/2 = 3 small, 8/2 = 4 medium


def _sim(rows, long=True, stop=95.0, **kw):
    return simulate(*ohlc(rows), 0, long, stop, Rule(**kw), 0.0, _cfg())


def _cfg():
    from trademind.shared.config import load_config
    return load_config("config")


def test_measure_target_stop_time_and_gaps() -> None:
    # entry 100, risk 5, target 110
    t = _sim([(100, 104, 99, 103), (103, 111, 102, 108)])
    assert t["exit_reason"] == "TARGET" and t["exit"] == 110 and t["gross_r"] == pytest.approx(2.0)
    t = _sim([(100, 104, 94, 96)])                                   # stop on the entry day
    assert t["exit_reason"] == "STOP" and t["gross_r"] == pytest.approx(-1.0)
    t = _sim([(100, 112, 94, 100)])                                  # both in one day: stop first
    assert t["exit_reason"] == "STOP"
    t = _sim([(100, 101, 99, 100), (90, 92, 88, 91)])                # gap through the stop
    assert t["exit_reason"] == "STOP" and t["exit"] == 90 and t["gross_r"] == pytest.approx(-2.0)
    t = _sim([(100, 101, 99, 100), (115, 116, 114, 115)])            # gap through the target
    assert t["exit_reason"] == "TARGET" and t["exit"] == 115
    t = _sim([(100, 101, 99, 100)] * 25, max_hold=20)                # time limit at day 20's close
    assert t["exit_reason"] == "TIME" and t["days_held"] == 20
    t = _sim([(100, 101, 99, 100)] * 5)                              # data ends first
    assert t["exit_reason"] == "PERIOD_END" and t["days_held"] == 5
    assert _sim([(94, 95, 93, 94)]) is None                          # opens beyond the stop
    t = _sim([(100, 101, 89, 90)], long=False, stop=105.0)           # short: target 90
    assert t["exit_reason"] == "TARGET" and t["gross_r"] == pytest.approx(2.0)
    assert t["net_r"] < t["gross_r"] and t["cost_r"] > 0


def _random_daily(n=900, seed=5):
    rng = np.random.default_rng(seed)
    c = 500 * np.exp(np.cumsum(rng.normal(0, 0.018, n)))
    o = c * (1 + rng.normal(0, 0.004, n))
    h = np.maximum(o, c) * (1 + rng.uniform(0.001, 0.015, n))
    lo = np.minimum(o, c) * (1 - rng.uniform(0.001, 0.015, n))
    ts = pd.bdate_range("2012-01-02", periods=n, tz="Asia/Kolkata")
    return pd.DataFrame({"ts": ts, "open": o, "high": h, "low": lo, "close": c})


def test_events_use_only_data_known_at_confirmation() -> None:
    """A word and its trade don't change when later bars are cut off, except a trade that then
    runs into the end of the data."""
    d = _random_daily()
    full = pd.DataFrame(symbol_events(d, "X", _cfg()))
    assert len(full) > 20 and set(full["side"]) == {"LONG", "SHORT"}
    cut_at = len(d) - 200
    cut = pd.DataFrame(symbol_events(d.iloc[:cut_at], "X", _cfg()))
    last_day = d["ts"].dt.date.iloc[cut_at - 1]
    done = cut[cut["exit_reason"] != "PERIOD_END"]
    merged = done.merge(full, on=["confirmed", "word", "side"], suffixes=("", "_full"))
    assert len(merged) == len(done)
    assert (merged["net_r"] - merged["net_r_full"]).abs().max() < 1e-12
    assert (pd.to_datetime(cut["confirmed"]).dt.date <= last_day).all()


def test_word_summary_and_picture() -> None:
    ev = pd.DataFrame(symbol_events(_random_daily(), "X", _cfg()))
    s = word_summary(ev)
    assert s["n"].sum() == len(ev) and {"word", "side", "net_r", "positive_years"} <= set(s.columns)
    svg = word_svg("LL3 LH2 HL1 HH2", "LONG")
    assert svg.count(",") == 5 and 'class="up"' in svg


# ---- step 3: walk-forward picking (D41) ----------------------------------------------------

from trademind.services.patterns import select as sel  # noqa: E402


def occurrences(edge: bool, years=range(2010, 2026), n=400, seed=2) -> pd.DataFrame:
    """Long occurrences of 8 words; with `edge`, word GOOD wins +1.6R in 50% of cases (mean about
    +0.3R) while the rest lose; without it, every word is the same coin."""
    rng = np.random.default_rng(seed)
    rows = []
    words = ["GOOD"] + [f"W{k}" for k in range(7)]
    for y in years:
        days = pd.bdate_range(f"{y}-01-02", f"{y}-12-28")
        for _ in range(n):
            w = words[rng.integers(0, len(words))]
            p = 0.5 if (edge and w == "GOOD") else 0.36
            r = 1.6 if rng.random() < p else -1.0
            rows.append({"confirmed": days[rng.integers(0, len(days))].date(), "word": w, "side": "LONG",
                         "net_r": r + rng.normal(0, 0.05)})
    rows.append({"confirmed": date(2012, 3, 1), "word": "GOOD", "side": "SHORT", "net_r": 50.0})
    return pd.DataFrame(rows)


from datetime import date  # noqa: E402


def test_walk_forward_keeps_a_real_pattern(cfg) -> None:
    wf = sel.walk_forward(occurrences(True), cfg.settings.validation.holdout_start)
    assert [y.year for y in wf.years] == list(range(2016, 2026))
    assert all("GOOD" in y.picked for y in wf.years)
    assert sum(len(y.picked) for y in wf.years) <= 13         # a noise word slips in now and then
    g = sel.gate(wf, 20, cfg.settings.validation)
    assert g["passed"], g["checks"]
    assert "VERDICT: PASS" in sel.format_report(wf, g)


def test_walk_forward_rejects_noise(cfg) -> None:
    wf = sel.walk_forward(occurrences(False), cfg.settings.validation.holdout_start)
    assert not sel.gate(wf, 20, cfg.settings.validation)["passed"]


def test_picking_never_sees_the_test_year_or_the_embargo() -> None:
    occ = occurrences(True)
    late = (pd.to_datetime(occ["confirmed"]) >= "2019-11-17")    # inside 2019's 45-day gap, and later
    noisy = occ.copy()
    noisy.loc[late, "net_r"] = -5.0
    a = sel.walk_forward(occ, date(2026, 5, 1))
    b = sel.walk_forward(noisy, date(2026, 5, 1))
    assert [y.picked for y in a.years if y.year <= 2020] == [y.picked for y in b.years if y.year <= 2020]


def test_walk_forward_refuses_holdout_rows() -> None:
    occ = occurrences(True, years=range(2020, 2027))
    with pytest.raises(ValueError, match="holdout"):
        sel.walk_forward(occ, date(2026, 5, 1))


def test_pick_words_rules() -> None:
    occ = occurrences(True)
    assert sel.pick_words(occ[occ["side"] == "LONG"]) == ["GOOD"]
    assert sel.pick_words(occ.iloc[:50]) == []                   # too few occurrences per word


# ---- step 4: support and resistance levels -------------------------------------------------

from trademind.services.patterns.levels import levels_at, touches_at  # noqa: E402


def _p(kind, i, price, conf=None):
    return Pivot(kind, i, price, i + 3 if conf is None else conf)


def test_levels_cluster_touches_within_half_atr() -> None:
    piv = [_p("L", 10, 100.0), _p("H", 20, 110.0), _p("L", 30, 100.4), _p("H", 40, 109.8),
           _p("L", 50, 104.0), _p("H", 60, 110.3), _p("L", 70, 99.7)]
    a = np.full(100, 1.0)                                      # tolerance 0.5
    lv = levels_at(piv, a, 99)
    assert [(round(x.price, 2), x.strength, x.highs, x.lows) for x in lv] == [
        (100.03, 3, 0, 3), (110.03, 3, 3, 0)]
    assert lv[0].touches == (10, 30, 70)                       # 104 is alone: no level


def test_levels_use_only_confirmed_pivots_in_lookback() -> None:
    piv = [_p("L", 10, 100.0), _p("L", 30, 100.2, conf=60), _p("L", 400, 100.1)]
    a = np.full(500, 1.0)
    assert levels_at(piv, a, 50) == []                          # the second touch is not confirmed yet
    assert levels_at(piv, a, 60)[0].strength == 2
    assert levels_at(piv, a, 403) == []                         # the old touches are out of the lookback


def test_role_reversal_counts_highs_and_lows_together() -> None:
    piv = [_p("H", 10, 120.0), _p("L", 30, 120.3)]
    (lv,) = levels_at(piv, np.full(50, 1.0), 49)
    assert (lv.highs, lv.lows) == (1, 1)


def test_touches_at_counts_only_earlier_visible_turns() -> None:
    p_new = _p("L", 80, 100.1, conf=85)
    piv = [_p("L", 10, 100.0), _p("H", 40, 100.3), _p("L", 60, 103.0), _p("L", 82, 100.0, conf=90), p_new]
    a = np.full(100, 1.0)
    assert touches_at(p_new, piv, a, 85) == 2                   # 10 and 40; 82 isn't confirmed or earlier


def test_levels_ignore_later_bars() -> None:
    rng = np.random.default_rng(9)
    c = 100 + np.cumsum(rng.normal(0, 1.5, 700))
    h, lo = c + rng.uniform(0.2, 1.5, 700), c - rng.uniform(0.2, 1.5, 700)
    for i in (300, 520):
        full = find_swings(h, lo, c)
        cut = find_swings(h[: i + 1], lo[: i + 1], c[: i + 1])
        a_cut = atr(h[: i + 1], lo[: i + 1], c[: i + 1])
        assert levels_at(full, atr(h, lo, c), i) == levels_at(cut, a_cut, i)


# ---- step 5: words split by levels (D42) ---------------------------------------------------

def test_occurrences_record_level_touches_causally() -> None:
    d = _random_daily()
    full = pd.DataFrame(symbol_events(d, "X", _cfg()))
    assert "level_touches" in full and full["level_touches"].max() >= 1
    cut = pd.DataFrame(symbol_events(d.iloc[: len(d) - 200], "X", _cfg()))
    m = cut.merge(full, on=["confirmed", "word", "side"], suffixes=("", "_full"))
    assert len(m) == len(cut) and (m["level_touches"] == m["level_touches_full"]).all()


def test_level_context_splits_words() -> None:
    occ = pd.DataFrame({"word": ["A", "A"], "level_touches": [0, 2], "side": "LONG"})
    assert list(sel.with_context(occ, "level")["word"]) == ["A @-", "A @L"]
    assert list(sel.with_context(occ, "none")["word"]) == ["A", "A"]
    with pytest.raises(ValueError):
        sel.with_context(occ, "moon")


# ---- step 6: market trend and strong levels (D43) ------------------------------------------

def test_fixed_rule_keeps_only_its_occurrences_and_compares_with_all_longs() -> None:
    occ = occurrences(True, years=range(2014, 2019))
    rng = np.random.default_rng(4)
    occ["market_up"] = rng.random(len(occ)) < 0.6
    occ["level_touches"] = rng.integers(0, 4, len(occ))
    keep = sel.rule_trend_strong(occ)
    wf = sel.fixed_rule(occ, date(2026, 5, 1), keep)
    longs = occ[occ["side"] == "LONG"]
    y16 = longs[pd.to_datetime(longs["confirmed"]).dt.year == 2016]
    (t16,) = [y for y in wf.years if y.year == 2016]
    assert t16.all_n == len(y16) and t16.kept_n == int(sel.rule_trend_strong(y16).sum())
    assert wf.kept["market_up"].all() and (wf.kept["level_touches"] >= 2).all()
    assert [y.year for y in wf.years] == [2016, 2017, 2018]


# ---- option A: 15-minute charts, intraday trade (D44) -------------------------------------

from datetime import time  # noqa: E402

from trademind.services.patterns.intraday import simulate_day, symbol_events_15  # noqa: E402


def test_intraday_trade_exits() -> None:
    cfg = _cfg()
    rows = [(100, 101, 99, 100.5), (100.5, 103, 100, 102), (102, 111, 101, 110), (110, 110, 109, 109.5)]
    o, h, lo, c = ohlc(rows)
    t = simulate_day(o, h, lo, c, 0, 3, True, True, 95.0, Rule(), 0.0, cfg)
    assert t["exit_reason"] == "TARGET" and t["exit"] == 110
    t = simulate_day(o, h, lo, c, 0, 2, True, True, 95.0, Rule(), 0.0, cfg)      # 15:15 bar is index 2
    assert t["exit_reason"] == "SQUAREOFF" and t["exit"] == 102                  # out at its open
    t = simulate_day(o, h, lo, c, 0, 2, False, True, 95.0, Rule(), 0.0, cfg)     # no 15:15 bar
    assert t["exit_reason"] == "SQUAREOFF" and t["exit"] == 102                  # last close
    t = simulate_day(o, h, lo, c, 0, 3, True, False, 104.0, Rule(), 0.0, cfg)    # short stopped
    assert t["exit_reason"] == "STOP" and t["net_r"] < -1


def _intraday_bars(days=40, seed=7):
    from trademind.shared.clock import session_grid
    cfg = _cfg()
    rng = np.random.default_rng(seed)
    frames = []
    price = 500.0
    for d in pd.bdate_range("2024-01-01", periods=days).date:
        grid = session_grid(d, cfg.settings.session.open, cfg.settings.session.close, 15)
        c = price * np.exp(np.cumsum(rng.normal(0, 0.004, len(grid))))
        o = np.r_[price, c[:-1]]
        frames.append(pd.DataFrame({"ts": grid, "open": o, "high": np.maximum(o, c) * 1.001,
                                    "low": np.minimum(o, c) * 0.999, "close": c, "volume": 1000}))
        price = c[-1]
    return pd.concat(frames, ignore_index=True)


def test_intraday_events_enter_same_day_in_window_and_ignore_later_bars() -> None:
    b = _intraday_bars()
    ev = pd.DataFrame(symbol_events_15(b, "X", _cfg()))
    assert len(ev) > 20 and set(ev["side"]) == {"LONG", "SHORT"}
    t = pd.to_datetime(ev["ts"]).dt.tz_convert("Asia/Kolkata")
    assert ((t.dt.time >= time(9, 30)) & (t.dt.time < time(14, 30))).all()
    assert (t.dt.date == pd.to_datetime(ev["confirmed"]).dt.date).all()
    cut = pd.DataFrame(symbol_events_15(b.iloc[: len(b) - 25 * 5], "X", _cfg()))
    m = cut.merge(ev, on=["ts", "word", "side"], suffixes=("", "_full"))
    assert len(m) == len(cut) and (m["net_r"] - m["net_r_full"]).abs().max() < 1e-12


# ---- confluence voting (D45) ----------------------------------------------------------------

def test_votes_count_four_signals() -> None:
    occ = pd.DataFrame({"confirmed": [date(2017, 3, 1), date(2017, 3, 2), date(2018, 1, 5)],
                        "word": ["A", "B", "A"], "level_touches": [2, 0, 1],
                        "stock_up": [True, False, True], "market_up": [True, False, False]})
    v = sel.votes(occ, {2017: ["A"], 2018: []})
    assert list(v["shape"]) == [True, False, False]          # 2018 picked nothing
    assert list(v["votes"]) == [4, 0, 1]


# ---- D50 forward paper scan ---------------------------------------------------------------

from trademind.services.patterns import paper as fp  # noqa: E402


def test_paper_scan_applies_the_entry_rule() -> None:
    d = _random_daily(n=1200, seed=11)
    since = d["ts"].dt.date.iloc[400]
    rows = pd.DataFrame(fp.scan(d, "X", _cfg(), since))
    taken = rows[rows["status"].isin(["open", "closed"])]
    assert len(taken) >= 5 and (rows["status"] == "skipped").any()
    assert (taken["close_loc"] >= 2 / 3).all() and (taken["stop_pct"] > 2).all()
    weak = rows[rows["why"] == "weak close"]
    assert (weak["close_loc"] < 2 / 3).all()
    assert (pd.to_datetime(rows["confirmed"]).dt.date >= since).all()


def test_paper_scan_pending_on_last_day_and_stable_history() -> None:
    d = _random_daily(n=1200, seed=11)
    since = d["ts"].dt.date.iloc[400]
    full = pd.DataFrame(fp.scan(d, "X", _cfg(), since))
    strong = full[full["status"].isin(["open", "closed"])].iloc[3]
    cut_at = int(np.flatnonzero(d["ts"].dt.date.to_numpy() == strong["confirmed"])[0]) + 1
    cut = pd.DataFrame(fp.scan(d.iloc[:cut_at], "X", _cfg(), since))
    last = cut.iloc[-1]
    assert last["status"] == "pending" and last["confirmed"] == strong["confirmed"]
    done = cut[cut["status"] == "closed"]
    m = done.merge(full, on=["confirmed", "word"], suffixes=("", "_full"))
    assert len(m) == len(done) and (m["net_r"] - m["net_r_full"]).abs().max() < 1e-12
