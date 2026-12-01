"""Buy and sell volume from Kite tick snapshots (T28): Lee-Ready on snapshots.

Kite streams about one snapshot a second per instrument, not every trade. Each snapshot's new
volume (the change in the day's traded volume) is classified as:
- **buy** if the last price is at or above the best ask of the previous snapshot, **sell** if at or
  below its best bid (`how = "quote"`);
- otherwise by the tick rule: up from the previous last price buy, down sell (`how = "tick"`);
- an unchanged price keeps the previous side (`how = "carry"`); with no previous side, unknown.
The first snapshot after a (re)start has no previous volume, so its volume is unknown, not zero.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class DeltaState:
    volume: int | None = None
    price: float | None = None
    bid: float | None = None
    ask: float | None = None
    side: str | None = None


@dataclass(frozen=True)
class Classified:
    new_volume: int  # 0 when unknown or none
    side: str | None  # "buy", "sell" or None (unknown)
    how: str  # "quote", "tick", "carry", "none" (no new volume) or "unknown"


def classify(
    st: DeltaState, price: float, volume: int | None, bid: float | None, ask: float | None
) -> Classified:
    """Classify one snapshot against the previous one, then update the state."""
    new = 0 if volume is None or st.volume is None else max(0, volume - st.volume)
    if volume is not None and st.volume is not None and volume < st.volume:
        new = 0  # a reset (new session or bad tick): nothing to classify
    if new == 0:
        out = Classified(0, None, "none" if st.volume is not None else "unknown")
    elif st.ask is not None and price >= st.ask:
        out = Classified(new, "buy", "quote")
    elif st.bid is not None and price <= st.bid:
        out = Classified(new, "sell", "quote")
    elif st.price is not None and price > st.price:
        out = Classified(new, "buy", "tick")
    elif st.price is not None and price < st.price:
        out = Classified(new, "sell", "tick")
    elif st.side is not None:
        out = Classified(new, st.side, "carry")
    else:
        out = Classified(new, None, "unknown")
    if out.side is not None:
        st.side = out.side
    if volume is not None:
        st.volume = volume
    st.price, st.bid, st.ask = price, bid, ask
    return out
