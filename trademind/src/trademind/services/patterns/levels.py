"""Support and resistance lines from swing points, as a trader draws them (T26 step 4).

A **level** is a zone where two or more swing points (highs or lows: old resistance often becomes
support) sat close together: each within `TOL_ATR` x ATR14 of its neighbour, the zone at most twice
that wide. Its price is the mean of the touches and its strength the number of touches.

`levels_at(i)` uses only pivots confirmed by bar i and whose extreme lies in the last `LOOKBACK`
bars, so a level is only ever drawn from turns a trader could already see (PLAN 5.4).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from trademind.services.patterns.swings import Pivot

LOOKBACK = 250  # sessions, about one year
TOL_ATR = 0.5  # touches within half a day's normal range belong to one level
MIN_TOUCHES = 2


@dataclass(frozen=True, slots=True)
class Level:
    price: float  # mean of the touch prices
    touches: tuple[int, ...]  # bars of the touching pivots, in time order
    highs: int  # how many touches were swing highs
    lows: int  # how many were swing lows

    @property
    def strength(self) -> int:
        return len(self.touches)

    @property
    def first(self) -> int:
        return self.touches[0]


def levels_at(
    pivots: list[Pivot],
    atr: np.ndarray,
    i: int,
    lookback: int = LOOKBACK,
    tol_atr: float = TOL_ATR,
    min_touches: int = MIN_TOUCHES,
    exclude: Pivot | None = None,
) -> list[Level]:
    """Levels a trader could draw at the close of bar i, strongest first, then by price.
    `exclude` leaves one pivot out (to ask whether *other* turns made a level at its price)."""
    a = atr[i]
    if not np.isfinite(a) or a <= 0:
        return []
    known = sorted(
        (p for p in pivots if p.confirmed <= i and p.i > i - lookback and p is not exclude),
        key=lambda p: (p.price, p.i),
    )
    tol = tol_atr * a
    groups: list[list[Pivot]] = []
    for p in known:
        # a zone: each touch within tol of its neighbour, the whole zone at most 2 x tol wide
        if groups and p.price - groups[-1][-1].price <= tol and p.price - groups[-1][0].price <= 2 * tol:
            groups[-1].append(p)
        else:
            groups.append([p])
    out = []
    for g in groups:
        if len(g) >= min_touches:
            g = sorted(g, key=lambda p: p.i)
            out.append(
                Level(
                    float(np.mean([p.price for p in g])),
                    tuple(p.i for p in g),
                    sum(p.kind == "H" for p in g),
                    sum(p.kind == "L" for p in g),
                )
            )
    return sorted(out, key=lambda lv: (-lv.strength, lv.price))


def touches_at(
    pivot: Pivot,
    pivots: list[Pivot],
    atr: np.ndarray,
    i: int,
    lookback: int = LOOKBACK,
    tol_atr: float = TOL_ATR,
) -> int:
    """How many *earlier* swing points sat within tolerance of this pivot's price, as known at bar i
    (0 = the turn happened at no visible level)."""
    a = atr[i]
    if not np.isfinite(a) or a <= 0:
        return 0
    tol = tol_atr * a
    return sum(
        1
        for p in pivots
        if p is not pivot
        and p.confirmed <= i
        and p.i < pivot.i
        and p.i > i - lookback
        and abs(p.price - pivot.price) <= tol
    )
