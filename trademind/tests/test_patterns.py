"""T26 step 1: swing points on daily bars."""

from __future__ import annotations

import numpy as np
import pandas as pd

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
