# Hypotheses

New strategy ideas, written as exact specs **before** any result is seen. Each one enters the build only after the owner approves it (STRATEGIES Part E). Every one tested on real data adds to the Bonferroni count for all strategies (PLAN 9.3), so only ideas with a reason from market structure belong here.

| Id | Strategy | Status |
|---|---|---|
| H01 | `orb_trend` v1: `orb_momentum` plus the hourly trend | proposed 2026-12-01 |
| H02 | `orb_retest` v1: buy the retest of the broken opening range | proposed 2026-12-01 |

## How H01 and H02 would be tested

1. **More history.** Download 1-minute candles from 2016-01-01 for the 12 stocks and 2 indices. Kite serves them back to at least January 2016 (checked 2026-11-30).
2. **Research period** for both: **2016-06-01 to 2026-04-30**. Data starts 2016-01-01, which leaves 5 months of warmup. Ten years gives roughly 10 times the trades of the one-year run. The holdout window stays fixed (D29).
3. **Baseline.** Run `orb_momentum` v1 over the same ten years. It's the same hypothesis as before, so it adds nothing to the Bonferroni count. It shows whether the one-year result (D33) was typical.
4. **Read the results the same way as D33:**
   - gross expectancy above 2x the cost per trade, with at least 100 trades;
   - then the full promotion gate, including the year-by-year stability condition (PLAN 9.3 condition 6), before any holdout look.

## Known limits

- **Hindsight in the stock list:** the 12 stocks are today's large caps, chosen with hindsight, and ten years makes that bias larger. A point-in-time list for intraday would need 1-minute data for about 130 stocks (about 4 hours of downloading and 3.5 GB). That's deferred (D35).
- **One research year already seen:** 2025-05..2026-04 is inside the new research period. These specs weren't chosen from it, but its numbers are known.

## Open questions for the owner

1. **Holdout looks.** As new strategy ids, `orb_trend` and `orb_retest` would each get 2 holdout looks of their own. Should they instead **share** `orb_momentum`'s 2 looks? That's stricter, since they're variations of the same idea.
   - **Recommendation:** share them. That needs a small ledger change: a `family` field on each strategy.
2. **Research period.** Is 2016-06-01..2026-04-30 the right window, including the year already seen?
   - **Recommendation:** yes. Leaving it out would throw away a tenth of the data for little gain, because nothing in these specs was fitted to it.
3. **Approve H01 and H02** as written? After approval, parameters change only through a new version.
