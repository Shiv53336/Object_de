# Hypotheses

New strategy ideas, written as exact specs **before** any result is seen. Each one enters the build only after the owner approves it (STRATEGIES Part E). Every one tested on real data adds to the Bonferroni count for all strategies (PLAN 9.3), so only ideas with a reason from market structure belong here.

| Id | Strategy | Status |
|---|---|---|
| H01 | `orb_trend` v1: `orb_momentum` plus the hourly trend | not built: a T24 feature (D38) |
| H02 | `orb_retest` v1: buy the retest of the broken opening range | not built: T24 detector `retest_break` (D38) |

## Outcome (2026-12-01)

The owner approved the T24 learned-filter design instead of testing H01 and H02 as fixed strategies (D38). The test plan and open questions that were here are superseded: neither spec adds a ledger line or uses holdout looks.
