"""Which 1-minute history the event build needs (T24 section 1).

Each stock is downloaded for its stints in the universe that reach past `since`, plus a margin
before each stint for intraday warmup (time-of-day volume, ATR, hourly trend). Daily context comes
from the day store, so the margin does not need to cover daily features.
"""

from __future__ import annotations

from datetime import date, timedelta

from trademind.services.swing.universe import Universe

MARGIN_DAYS = 60  # calendar days of intraday warmup before a stint (about 40 sessions)


def download_plan(
    u: Universe, since: date, end: date, margin_days: int = MARGIN_DAYS
) -> dict[str, tuple[date, date]]:
    """Kite symbol -> (first, last) calendar date to download. Stints ending before `since` or
    starting after `end` are left out; a symbol with several stints gets one span covering them."""
    plan: dict[str, tuple[date, date]] = {}
    for st in u.stints:
        if st.kite_symbol is None:
            continue
        last = end if st.end is None else min(st.end, end)
        if last < since or st.start > end:
            continue
        first = max(st.start, since) - timedelta(days=margin_days)
        if st.kite_symbol in plan:
            a, b = plan[st.kite_symbol]
            first, last = min(a, first), max(b, last)
        plan[st.kite_symbol] = (first, last)
    return dict(sorted(plan.items()))


def year_chunks(first: date, last: date) -> list[tuple[date, date]]:
    """Calendar-year pieces of [first, last], so a stopped download resumes by year."""
    out = []
    a = first
    while a <= last:
        b = min(date(a.year, 12, 31), last)
        out.append((a, b))
        a = b + timedelta(days=1)
    return out


def chunk_done(stored: list[date], a: date, b: date, slack_days: int = 10) -> bool:
    """True when the store already has sessions near both ends of [a, b] (holidays and the first
    listing day make exact ends unreliable). `stored` is sorted."""
    import bisect

    def any_in(lo: date, hi: date) -> bool:
        i = bisect.bisect_left(stored, lo)
        return i < len(stored) and stored[i] <= hi

    span = timedelta(days=slack_days)
    return any_in(a, min(a + span, b)) and any_in(max(b - span, a), b)
