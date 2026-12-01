# What TRADEMIND has learned

The research memory. Each test adds what it taught, not only whether it passed. The decisions behind each line are in `DECISIONS.md`. The automatic part at the end is rebuilt by `trademind learn --write` from every saved test.

## Lessons so far (2026-12-01)

1. **Intraday stock trading on chart rules is a dead end for us.**
   - Phase 1 (D33) and the 15-minute swing words (D44) lose before costs, or cannot cover intraday costs of 0.09R to 0.16R a trade.
   - Research agrees: technical rules rarely survive data-snooping corrections and costs in stock markets (Park and Irwin, 2007).
2. **Daily charts are cheaper but still roughly break-even.**
   - Every daily long swing turn since 2016 nets about 0R after about 0.06R of costs.
   - Shapes, levels, trend, voting and daily OI moved this by at most about +0.05R, and nothing held on unseen data (D41-D47).
3. **Traps are the main loss, not exits.**
   - 30% of daily entries are traps: stopped without ever reaching +0.5R, at -1.1R each. Only 5% are give-backs.
   - A weak confirmation close (37% traps) and a stop under 2% away (46%) warn of them. Volume, gaps and levels do not.
   - That rule is on forward paper (D50).
4. **Moves are too small for a 2R target.** Only about 20% of daily turns ever reach +2R, and 36% end on the 20-day limit.
5. **Buying swing lows works better when the whole market is weak.** The learning loop found this on its own; nobody asked for it.
   - Daily long turns net about +0.13R to +0.28R with the Nifty below its 200-day average, and about 0R above it, across every daily variant.
   - Year by year (2010-2026), weak-market turns beat the year's average in 13 of 15 years.
   - They still lost in the long bear markets of 2011 and 2015. Without 2020 the average is only +0.058R.
   - Seen on all research years, so it can only be tested on new data.
6. **The daily edges are fading.** The last three years (2024-2026) are worse than the earlier ones in every daily variant, by about 0.1R to 0.3R.
7. **Buying options on expiry day loses; selling earns a premium with fat tails.**
   - Long straddles: -15% to -18% of the premium, 30% wins.
   - BANKNIFTY short open-to-close passed research: +12.2% of premium, 8 of 10 years positive, worst day -402% (D49).
9. **Momentum, slow and diversified, has the best long-run record but cannot be proven yet** (D52).
   - Holding the 30 strongest Nifty 100 stocks, rebalanced each June and December, returned 13.7% a year (2010-2026), against 11.1% for equal weight and 10.0% for the Nifty 50, after costs.
   - It beat equal weight in only 10 of 17 years and lagged badly in 2015-2016. 32 half-years cannot prove an edge of 2-3 points a year.
8. **Fresh futures long positions help a little.** Long build-up beat the baseline in 9 of 11 years, but failed its holdout (D46, D47).

## What the system checks automatically (T32)

After any test, `trademind learn` reports for every saved trade set:
- the edge before and after costs;
- traps and give-backs;
- how often trades reach +1R and +2R;
- positive years;
- the last three years against the earlier ones;
- the result with the Nifty above and below its 200-day average.

It then names the next test by fixed rules (`services/learning/diagnose.py`):
- no gross edge: change the signal;
- costs above the gross edge: a longer timeframe;
- traps of 25% or more: an entry confirmation;
- give-backs of 10% or more: an exit change;
- few trades reaching 2R with many time exits: a nearer target or a longer hold;
- a regime gap of 0.1R or more: a market filter;
- recent decay: find what changed;
- under half of years positive: do not trade it.

A proposal runs only after the owner approves it, as a new ledger hypothesis with its rules fixed first.

## Automatic part

<!-- learn:auto:start -->
Updated by `trademind learn --write` on 2026-12-01 17:35.

| test | trades | win rate | gross R | cost R | net R | traps | give-backs | positive years | net R, Nifty up / down |
|---|---|---|---|---|---|---|---|---|---|
| daily: every long swing turn (2016+) | 13634 | 44% | +0.076 | +0.063 | +0.012 | 30% | 5% | 4/11 | -0.020 / +0.132 |
| daily: shapes picked walk-forward (D41) | 1232 | 43% | +0.089 | +0.064 | +0.026 | 32% | 5% | 6/11 | +0.016 / +0.048 |
| daily: shapes + levels (D42) | 487 | 46% | +0.135 | +0.064 | +0.070 | 28% | 3% | 6/11 | -0.010 / +0.276 |
| daily: Nifty uptrend + strong level (D43) | 4923 | 42% | +0.030 | +0.065 | -0.035 | 31% | 5% | 4/11 | - / - |
| daily: 2+ of 4 votes (D45) | 9343 | 43% | +0.068 | +0.065 | +0.003 | 30% | 5% | 4/11 | -0.007 / +0.137 |
| daily: + futures long build-up (D46 A) | 4670 | 45% | +0.109 | +0.062 | +0.047 | 29% | 5% | 7/11 | +0.008 / +0.186 |
| daily: + Nifty PCR mood (D46 B) | 7811 | 44% | +0.091 | +0.063 | +0.029 | 29% | 5% | 5/11 | -0.001 / +0.216 |
| holdout May-Oct 2026: long build-up (D47) | 269 | 34% | -0.167 | +0.064 | -0.231 | - | - | 0/1 | - / - |
| 15-minute: every swing turn (D44) | 570161 | 40% | -0.049 | +0.091 | -0.140 | - | - | 0/11 | - / - |
| expiry BANKNIFTY long_open_close (D49, % of premium) | 465 | 30% | - | - | -0.178 | - | - | 1/10 | - / - |
| expiry BANKNIFTY short_open_close (D49, % of premium) | 465 | 68% | - | - | +0.122 | - | - | 8/10 | - / - |
| expiry BANKNIFTY short_prev_close (D49, % of premium) | 463 | 64% | - | - | +0.089 | - | - | 9/10 | - / - |
| expiry NIFTY long_open_close (D49, % of premium) | 414 | 31% | - | - | -0.150 | - | - | 1/11 | - / - |
| expiry NIFTY short_open_close (D49, % of premium) | 414 | 67% | - | - | +0.086 | - | - | 9/11 | - / - |
| expiry NIFTY short_prev_close (D49, % of premium) | 413 | 62% | - | - | +0.056 | - | - | 8/11 | - / - |

### What the rules say to try next

**daily: every long swing turn (2016+)**
- entries walk into traps (30% stopped without ever reaching +0.5R). Next: an entry confirmation: strong close, a retest of the level, or a stop beyond the crowded level.
- moves too small for the target (only 19% ever reached +2R; 36% ended on time). Next: a nearer target, or a longer holding period.
- depends on the market regime (-0.020R with the Nifty above its 200-day average, +0.132R below). Next: a market filter: trade only in a falling market.
- the edge is fading (last 3 years -0.097R, before +0.047R). Next: find what changed (costs, regime, crowding) before trusting older years.
- unstable from year to year (positive in 4 of 11 years). Next: do not trade it; any average comes from a few good years.

**daily: shapes picked walk-forward (D41)**
- entries walk into traps (32% stopped without ever reaching +0.5R). Next: an entry confirmation: strong close, a retest of the level, or a stop beyond the crowded level.
- the edge is fading (last 3 years -0.138R, before +0.090R). Next: find what changed (costs, regime, crowding) before trusting older years.

**daily: shapes + levels (D42)**
- entries walk into traps (28% stopped without ever reaching +0.5R). Next: an entry confirmation: strong close, a retest of the level, or a stop beyond the crowded level.
- moves too small for the target (only 21% ever reached +2R; 36% ended on time). Next: a nearer target, or a longer holding period.
- depends on the market regime (-0.010R with the Nifty above its 200-day average, +0.276R below). Next: a market filter: trade only in a falling market.
- the edge is fading (last 3 years -0.163R, before +0.154R). Next: find what changed (costs, regime, crowding) before trusting older years.

**daily: Nifty uptrend + strong level (D43)**
- costs eat the edge (gross +0.030R against costs 0.065R). Next: a longer holding period or timeframe, where the same costs are a smaller share.
- entries walk into traps (31% stopped without ever reaching +0.5R). Next: an entry confirmation: strong close, a retest of the level, or a stop beyond the crowded level.
- moves too small for the target (only 18% ever reached +2R; 37% ended on time). Next: a nearer target, or a longer holding period.
- unstable from year to year (positive in 4 of 11 years). Next: do not trade it; any average comes from a few good years.

**daily: 2+ of 4 votes (D45)**
- entries walk into traps (30% stopped without ever reaching +0.5R). Next: an entry confirmation: strong close, a retest of the level, or a stop beyond the crowded level.
- moves too small for the target (only 19% ever reached +2R; 36% ended on time). Next: a nearer target, or a longer holding period.
- depends on the market regime (-0.007R with the Nifty above its 200-day average, +0.137R below). Next: a market filter: trade only in a falling market.
- the edge is fading (last 3 years -0.102R, before +0.036R). Next: find what changed (costs, regime, crowding) before trusting older years.
- unstable from year to year (positive in 4 of 11 years). Next: do not trade it; any average comes from a few good years.

**daily: + futures long build-up (D46 A)**
- entries walk into traps (29% stopped without ever reaching +0.5R). Next: an entry confirmation: strong close, a retest of the level, or a stop beyond the crowded level.
- moves too small for the target (only 20% ever reached +2R; 37% ended on time). Next: a nearer target, or a longer holding period.
- depends on the market regime (+0.008R with the Nifty above its 200-day average, +0.186R below). Next: a market filter: trade only in a falling market.
- the edge is fading (last 3 years -0.046R, before +0.076R). Next: find what changed (costs, regime, crowding) before trusting older years.

**daily: + Nifty PCR mood (D46 B)**
- entries walk into traps (29% stopped without ever reaching +0.5R). Next: an entry confirmation: strong close, a retest of the level, or a stop beyond the crowded level.
- moves too small for the target (only 20% ever reached +2R; 37% ended on time). Next: a nearer target, or a longer holding period.
- depends on the market regime (-0.001R with the Nifty above its 200-day average, +0.216R below). Next: a market filter: trade only in a falling market.
- the edge is fading (last 3 years -0.142R, before +0.084R). Next: find what changed (costs, regime, crowding) before trusting older years.
- unstable from year to year (positive in 5 of 11 years). Next: do not trade it; any average comes from a few good years.

**holdout May-Oct 2026: long build-up (D47)**
- no edge before costs (mean gross -0.167R). Next: change the signal itself; filters cannot help a signal that loses before costs.
- unstable from year to year (positive in 0 of 1 years). Next: do not trade it; any average comes from a few good years.

**15-minute: every swing turn (D44)**
- no edge before costs (mean gross -0.049R). Next: change the signal itself; filters cannot help a signal that loses before costs.
- unstable from year to year (positive in 0 of 11 years). Next: do not trade it; any average comes from a few good years.

**expiry BANKNIFTY long_open_close (D49, % of premium)**
- unstable from year to year (positive in 1 of 10 years). Next: do not trade it; any average comes from a few good years.

**expiry NIFTY long_open_close (D49, % of premium)**
- unstable from year to year (positive in 1 of 11 years). Next: do not trade it; any average comes from a few good years.

<!-- learn:auto:end -->

## Closed loop scoreboard

<!-- arena:auto:start -->
Closed loop (D53): 6 variants, data through 2026-12-01, Bonferroni k=32

| variant | from | why it exists | seen 2016-26: trades / win / mean R | new days: closed / open | win | mean R | vs control | status |
|---|---|---|---|---|---|---|---|---|
| control | 2026-12-02 | every long swing turn (D40) | 13572 / 44% / +0.011 | 0 / 0 | - | - | - | control |
| entry | 2026-12-02 | entries walk into traps | 7107 / 47% / +0.054 | 0 / 0 | - | - | - | collecting (0/100) |
| market_down | 2026-12-02 | depends on the market regime | 2847 / 49% / +0.129 | 0 / 0 | - | - | - | collecting (0/100) |
| entry+market_down | 2026-12-02 | traps and the market regime | 1486 / 54% / +0.196 | 0 / 0 | - | - | - | collecting (0/100) |
| entry+target1.5 | 2026-12-02 | moves too small for 2R | 7111 / 48% / +0.038 | 0 / 0 | - | - | - | collecting (0/100) |
| entry+hold40 | 2026-12-02 | moves too small for 2R | 7097 / 44% / +0.107 | 0 / 0 | - | - | - | collecting (0/100) |

Seen 2016-26 columns are research years already studied: expectations, not evidence. Only the new-day columns count; a variant is judged at 100 closed trades.
<!-- arena:auto:end -->
