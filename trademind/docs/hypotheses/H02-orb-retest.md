# H02 `orb_retest` v1: buy the retest of a broken opening range (proposed)

Status: **not built as a strategy (owner, 2026-12-01, D38).** Its entry is the T24 event detector `retest_break` (STRATEGIES F.4), without the hand-set filters. Written before any result for it was looked at.

Source: STRATEGIES Part E, "Retest entries: instead of entering on the breakout bar, wait for price to return to the broken level and hold."

## Idea

On real data, 25% to 33% of `orb_momentum` trades went straight to the stop without ever reaching +0.5R (`false_breakout_rate`, D33). Many breakouts fail at once.

Waiting for price to come back to the broken level, and **hold** there, filters out some of those failures. A breakout that can't hold the level cancels the setup instead of taking a loss. The stop also sits closer to the entry, so each R is cheaper and the same move is worth more R.

## Parameters (defaults, fixed before testing)

| Parameter | Default | Why this value |
|---|---|---|
| `or_minutes` | 15 | as C.1 |
| `breakout_end` | 11:00 | C.1's `entry_end`: the same breakouts as C.1 |
| `entry_end` | 12:00 | one hour after the last breakout, for the retest to happen |
| `max_retest_bars` | 6 | bars of the instance's timeframe after the breakout bar (30 minutes on 5-minute bars) |
| `retest_atr` | 0.25 | how close to the level counts as "came back": a quarter of `atr14` |
| `min_or_rvol` | 1.5 | as C.1 |
| `min_risk_pct` | 0.15 | as C.1 |
| `max_risk_pct` | 1.0 | as C.1 |
| `target_r` | 2.0 | as C.1 |
| `require_market_agree` | true | as C.1 |

## Rules (long; the short mirrors every inequality)

State is kept per symbol per session and reset in `on_day_start`. A breakout is found and recorded first; the retest that signals comes after it.

**Breakout**, at bar B:
- B meets C.1 conditions 1, 2, 4, 5, 6 and 7, with `breakout_end` in place of `entry_end`.
- Record `level = OR.high` and the breakout bar.
- Nothing is emitted at B.

**Retest**, at bar R, a later bar of the same timeframe. Signal at R's close when all hold:
1. R is one of the `max_retest_bars` bars after B, and R's open time is before `entry_end`.
2. `low[R] <= level + retest_atr * atr14[R]`: price came back to the level. Missing `atr14` means no signal.
3. `close[R] > level`: the level held.
4. `close[R] > vwap[R]`.
5. If `require_market_agree` and the symbol is not the market symbol, `market_above_vwap` is true. Skipped if `BarView.market` is `None`.
6. `stop = min(low)` over bars B..R inclusive. Risk bounds (`min_risk_pct` to `max_risk_pct`) hold on `close[R]`.

**Cancelled.** The setup is cancelled for the session, with nothing emitted, if any of these happens:
- any bar from B onward closes **below** `level`;
- `max_retest_bars` pass without a retest;
- `entry_end` is reached.

**Limits.** At most one signal per symbol per session, as in C.1.

**Then:**
- `target = close + target_r * (close - stop)`;
- `time_exit = None`;
- square-off as for every Part C strategy.

**Short:** `level = OR.low`. Price came back up to the level: `high[R] >= level - retest_atr * atr14[R]`. The level held: `close[R] < level`. Also `close < vwap`, the market below VWAP, and `stop = max(high)` over B..R.

**Extra features to log:** `level`, `breakout_ts`, `bars_to_retest`, `retest_extreme`, `or_width_pct`, `opening_dir`.

**Instances:** `orb_retest@5minute`, `orb_retest@15minute`.

## Tests (before code)

- **Long retest:**
  - breakout, then a dip to the level that closes above it: signal at the dip bar;
  - the stop is the lowest low from the breakout bar to the retest bar.
- **Each retest condition:** one negative test for each of 1 to 6, failing only that condition.
- **Cancellations:**
  - a close below the level cancels the setup, even if a later bar retests;
  - no retest within `max_retest_bars`;
  - a retest at or after `entry_end`.
- **Short:** the mirror of the long retest.
- **Causality:** the signal at R is unchanged when every bar after R is altered (PLAN 5.4).
