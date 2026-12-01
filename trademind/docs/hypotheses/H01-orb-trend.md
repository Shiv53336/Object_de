# H01 `orb_trend` v1: opening range breakout with the hourly trend (proposed)

Status: **not built as a strategy (owner, 2026-12-01, D38).** Its rule, `trend_60m` agreeing with the side, is a T24 feature, so the T25 filter tests it.
- Written before any result for it was looked at.
- The 2025-05..2026-04 scoreboard was never broken down by `trend_60m`, so this rule was not picked from data.

Source: STRATEGIES Part E, "Higher-timeframe filters", and A.7 ("turning it into a filter is a later spec change").

## Idea

`orb_momentum` lost because its breakouts didn't continue far enough. Its wins averaged 0.85-0.90R against losses of 0.86-0.91R (D33).

A breakout in the direction of the hourly trend has the larger move behind it. A breakout against that trend is more often a pause inside a range.

The filter doesn't change entries, stops or targets. It only removes counter-trend breakouts.

## Rules

Exactly STRATEGIES C.1 `orb_momentum` v1, conditions 1-8, with the same parameters and defaults, plus one condition:

9. **Long:** `trend_60m == "up"` on the signal bar (A.7: the label of the last 60-minute bar already closed by the signal bar's close). **Short:** `trend_60m == "down"`. `flat` or `unknown` means no signal.

Condition 2 is unchanged: only the **first** close beyond the opening range counts. If that bar fails condition 9, there is no signal for that symbol that session. A later breakout bar is not a second chance.

Scope, timeframes and logged features are the same as C.1. Instances: `orb_trend@5minute`, `orb_trend@15minute`.

## Tests (before code)

- **Condition 9 alone:** a hand-built day where C.1 signals, run with `trend_60m` set to `up`, `flat`, `down` and `unknown`:
  - longs fire on `up` only;
  - shorts fire on `down` only.
- **First breakout fails the trend:** a second breakout bar later the same session doesn't signal.
- **Signals otherwise match:** on a day with `trend_60m == "up"` throughout, `orb_trend` and `orb_momentum` give the same signal (entry, stop, target).
