# T24 Setup events, features and labels: design (approved, built)

Status: approved by the owner 2026-12-01 with all six recommendations plus a fourth detector, `retest_break` (D38); built the same day (see "As built" at the end). Written 2026-12-01, after the owner reopened intraday stock research under a new approach (DECISIONS D36). This is part 1 of a learned filter: it builds the data. Part 2, T25, trains and tests the filter walk-forward and is designed after this one is approved.

## Goal

Phase 1 (D33) asked "does this fixed rule set make money?" for six strategies, on 12 stocks over one year. It got about 150 trades each and the answer no. It could not answer the more useful question: **in which conditions does a setup work, and when is a breakout likely to be false?**

T24 builds the data to answer that:
1. **History:** 1-minute candles for every Nifty 100 member since 2016.
2. **Events:** every time a breakout setup appears, on every member stock on every day, whether or not a strategy would have taken it.
3. **Features:** about 30 facts known at the moment of the event.
4. **Labels:** what the trade would have made after costs, using the existing fill and cost model.

The result is one table, one row per event. T25 learns from it.

**What a filter can and can't do.** It can only skip events, never invent new ones. So it helps only if some identifiable group of events makes money after costs. If no such group exists across ten years and 100 stocks, the honest answer is that these breakouts don't work here, and T25 will say so.

## What changes and what does not

- **The core stays as it is.** `backtesting/session.py`, `paper_broker/broker.py`, `risk_engine/engine.py` and `strategy_engine/view.py` are not changed.
- **Events run through the normal engine.** Each detector below is an ordinary `Strategy` subclass. The event build calls `run_backtest` with an **events risk profile** in config: daily and open-position limits set high enough never to bind, loss rules effectively off. So every event gets a simulated trade with the same entry, stop, target, square-off, slippage and cost rules as any backtest.
- **One position per (instance, symbol) still applies** (PLAN 6). A second event on the same stock while the first is open is journalled as a rejected signal with `position_exists`. It keeps its features but has no label.
- **The six v1 strategies are unchanged.** D33 stands for them; none goes to the holdout.
- **No ledger lines.** An event build judges nothing, so it writes no hypothesis lines. T25 counts every filter it tests (D36).

## 1. History

- **Who:** every stock with a `kite_symbol` in `config/universe/nifty100.csv` (T21) that was a member at any time from 2016-01-01. About 120 to 130 symbols.
- **What:** 1-minute candles from 2016-01-01 to 2026-04-30 into the existing store, `data/bars/1minute/`. The day store (T18) already covers daily context from 2009.
- **Cost:** T21 estimated about 3.5 GB and 4 hours for 100 stocks, so about 4.5 GB and 5 to 6 hours here. It runs overnight on the laptop and resumes from the last stored day if interrupted.
- **Survivorship:** merged and delisted stocks Kite doesn't serve are missing. T21 measures that gap; D35 accepts it under 10% of member-days.
- **Splits and bonuses:** whether Kite's **minute** candles are adjusted is not yet checked (day candles are, D34). The existing `data crosscheck` compares each day's minute aggregate with the adjusted day candle. Run over every symbol-year, it shows any unadjusted split as a block of failed days starting at the split. A symbol with unexplained failures is left out until resolved, and the build reports it.
- **Closing auction:** irrelevant here. The research data ends 2026-04-30, before the 15:14 sessions (D37).

## 2. Event detectors (`strategy_engine/events/`)

A detector is the **trigger** of a setup without the hand-set filters. The filters become features, so T25 can find out whether they matter instead of assuming it.

All three detectors: stocks only (index trades are simulated as futures with very different costs); both sides; `5minute` and `15minute` instances; triggers only in `[09:30, 14:30)` so a trade has time to work before the 15:20 square-off; risk bounds `0.15% <= risk_pct <= 1.0%` as in STRATEGIES Part C; `target = close +/- 2R` from the signal close, as in C.1; no `time_exit`, so the square-off is the time barrier.

| Detector | Trigger at bar T (long; short mirrors) | Stop | Same pattern as |
|---|---|---|---|
| `orb_break` | first close above the 15-minute opening range high today | opening range low | C.1 `orb_momentum`, without conditions 4 to 7, and with triggers until 14:30 instead of 11:00 |
| `range_break` | the C.4 consolidation (three 4-bar blocks, each range smaller, last at most half the first), then a close above its high | low of the last block | C.4 `intraday_contraction`, without `in_play` (condition 1) and conditions 4, 5 and 7, and with a short side |
| `prev_day_break` | first close above the previous session's high today | lowest low of the 3 bars before the breakout bar | new |

Each detector's exact rules go into STRATEGIES as Part F with version `1`, written in the same numbered style as Part C, once the owner approves this design. They don't trade; they only produce events.

**Expected count.** A rough guess: 1 to 3 events per stock per day across detectors and timeframes, so roughly 300,000 to 700,000 events over about 2,500 sessions and 100 members a day. The build reports the real figure per detector and year.

## 3. Features (`services/events/features.py`)

Every signal's `features` dict already carries (STRATEGIES Part C, shared rules): `close`, `vwap`, `atr14`, `risk_pct`, `tod_rvol`, `or_rvol`, `gap_pct`, `market_above_vwap`, `trend_15m`, `trend_60m`, `daily_trend`. The session-start tags `vol_regime`, `is_expiry_day` and `market_regime` are known at the event too.

T24 adds these, all known at the close of bar T:

| Group | Features |
|---|---|
| Event | detector, side, timeframe, minutes since open, weekday, events already seen for this symbol today |
| Setup shape | `or_width_pct`; opening direction (C.1 condition 4) as a flag; breakout bar range / `atr14`; breakout bar close location in its range; stop distance / `atr14` |
| Levels | distance from VWAP, from the previous session's high and low, and from today's high and low so far, each in `atr14` units |
| Volume | `in_play` and rank by `or_rvol` (A.5); cumulative volume today vs the 20-session average to the same minute |
| Trend | stock return since open; return over the previous 5 and 20 sessions; previous close vs `sma20` and `sma50` |
| Market | NIFTY 50 return since open and gap; stock return since open minus NIFTY 50's |

**Never used:** `day_type` and the trap diagnostics. They are end-of-day values (PLAN 5.4) and would leak the outcome.

Every new feature gets the PLAN 5.4 causality test: computed on the full data and on data cut at row `i`, values up to `i` are equal.

## 4. Labels

Read from the simulated trade, so they include slippage and every cost in PLAN 7:

- `net_r` (the trade's `r_multiple`), `gross_r`, `cost_r`, `exit_reason` (`TARGET`, `STOP` or `SQUAREOFF`), `mfe_r`, `mae_r`, minutes held.
- `win = net_r > 0`. **This is the proposed target for T25** (open question 4).
- Rejected events (`position_exists`, `qty_too_small`) keep their features and get no label.

## Output

- `data/events/<detector>/<year>.parquet`: one row per event, with keys (`event_id`, `symbol`, `ts`, `detector`, `timeframe`, `side`), features, labels and `universe_id`.
- **Commands:**
  - `trademind events build --detector all --start 2016-01-01 --end 2026-04-30`: runs one year per call, resumes, and refuses holdout dates like any research run.
  - `trademind events summary`: events and labelled share per detector and year, win rate and mean `net_r` per year, and the 5 most common rejection reasons.
- `events summary` is the first real result. It shows, before any model, whether *any* detector's mean `net_r` is near zero or far below it. If every detector loses 0.3R per trade on average, a filter would have to remove most events and keep only winners, which is a warning sign before T25 starts.

## Tests (written before the code)

- **Detectors:** one positive test per side; one negative test per numbered condition that breaks only that condition (T22 style); first-break-only per session; nothing before 09:30 or from 14:30.
- **Events profile:** 20 events on one stock-day all become trades or `position_exists` rejections, never `max_trades_per_day`, `max_open_positions`, `consecutive_losses` or `daily_loss_limit`.
- **Features:** a causality test for every new feature; hand-built values for distances, ranks and cumulative volume.
- **Labels:** a hand-built day for each exit reason, checking `net_r`, `gross_r` and `cost_r`; `win` matches `net_r > 0`.
- **No leakage:** the event table has no `day_type` or trap column.
- **Build:** one year resumed after a stop gives the same file as an uninterrupted build; a holdout date is refused.
- **Guardrails:** `test_no_order_code.py` still passes. No new dependency in T24.

## Size

About 700 lines of code and 500 lines of tests. Build order:
1. download and crosscheck;
2. detectors;
3. events profile and build command;
4. features;
5. labels and output;
6. summary.

Steps 1 and 3 run on the laptop with real data; the rest is unit-tested first.

## What T25 will do (outline only, designed after this)

- **Walk-forward:** train on 2016-2019 and test on 2020; then train on 2016-2020 and test on 2021; and so on to 2026-04. Labels end the same day, so splitting on whole days leaks nothing.
- **Models:** logistic regression as a baseline and gradient-boosted trees, with fixed settings and seeds. Settings are tuned, if at all, only inside the training years.
- **Pass:** the filtered events must beat "take every event" and be above zero after costs, in at least 2/3 of test years (PLAN 9.3 condition 6), with the bootstrap and Bonferroni rules of condition 2.
- **Then:** detector plus frozen filter becomes a normal strategy version, run through the normal engine with normal risk limits, the fixed holdout once (D29), and forward paper. Retraining monthly is a new version each time, so every retrain counts.

## Open questions for the owner

1. **Detectors.** Start with `orb_break`, `range_break` and `prev_day_break`, stocks only, both sides, on `5minute` and `15minute`? Fades and reversals lost 0.19R to 0.30R before costs (D33) and are left out of v1. **Recommendation:** yes.
2. **Loose triggers.** Drop the hand-set filters (in play, `or_rvol >= 1.5`, market agrees, opening direction) from the triggers and keep them as features? **Recommendation:** yes. Otherwise the model can never learn whether they help.
3. **Exits.** Stop as in the table, target 2R from the signal close, square-off 15:20 as the time limit? **Recommendation:** yes. These match the existing strategies, so results can be compared with D33.
4. **Label.** `win = net_r > 0` after costs, with `net_r` kept for judging money made? **Recommendation:** yes. Money after costs is what counts; "hit 2R first" ignores winners closed at square-off.
5. **Model library (for T25).** scikit-learn, one new dependency. It has both the logistic baseline and a LightGBM-style tree model (`HistGradientBoostingClassifier`), and it installs cleanly on Windows. **Recommendation:** scikit-learn instead of LightGBM.
6. **Data.** About 4.5 GB and one overnight download on the laptop, plus the crosscheck. **Recommendation:** yes, after the T21 membership file is reviewed, since the download list comes from it.

## As built (2026-12-01)

- **Detectors:** STRATEGIES Part F v1, in `strategy_engine/events/detectors.py`, with their own registry: they can't be listed in `strategies.yaml`, run by `backtest` or written to the ledger. Four detectors on two timeframes give 8 instances: `orb_break`, `range_break`, `prev_day_break` and `retest_break` (F.4, the H02 entry, added by D38).
- **History:** `trademind data download --start 2016-01-01 --end <date> --universe universe/nifty100.csv` downloads every member's stints from `--start` with a 60-day warmup margin, plus the configured indices. It works one calendar year per symbol and skips years already stored, so it resumes after a stop or an expired Kite session. That's 170 stocks for 2016-2026.
- **Daily context** (`daily_trend`, `gap_pct`, previous high and low, returns, averages) comes from the Kite day candles in the day store. That's why the minute history only needs the 60-day margin. A stock without day candles falls back to days built from its minutes, and the chunk's sidecar lists it under `no_day_data`.
- **Build:** `trademind events build` (default 2016-01-01..2026-04-30) and `trademind events summary`. Each session uses only that day's members (`Universe.tradable_on`) plus NIFTY 50 for market features. In-play selection and the `or_rvol` rank are therefore taken across that day's members.
- **Storage:** one file per calendar quarter with every detector, `data/events/<year>-Q<n>.parquet`, plus a JSON sidecar. This replaces the per-detector, per-year files in "Output" above. A quarter loads about 5 months of 1-minute data for about 100 stocks, which fits in laptop memory. A quarter is rebuilt only when the universe, the detectors or the config hash change, or with `--rebuild`.
- **Columns:**
  - keys, `stop`, `target`, `approved`, `reject_reason`, `universe_id`, `detector_version`;
  - features prefixed `f_`;
  - labels `net_r`, `gross_r`, `cost_r`, `exit_reason`, `mfe_r`, `mae_r`, `minutes_held`, `win`.
- **Directional features are side-adjusted:** positive means in the trade's direction, so one model can learn from longs and shorts together. Examples: `vwap_dist_atr`, `ret_since_open`, `gap_pct_side`, `ret_5d_side`.
- **The hand-set filters are features:**
  - `in_play` and `or_rvol_rank`;
  - `opening_dir_agrees`;
  - `market_agrees`;
  - `trend_15m_agrees`, `trend_60m_agrees` (H01) and `daily_trend_agrees`;
  - `vwap_dist_atr`.
- **Tests** in `tests/test_events.py` (45):
  - every Part F condition, each with its own negative test;
  - causality, both for the detectors and for the features with the day cut;
  - the events risk profile never limits;
  - members only, by day;
  - no leaky columns;
  - holdout refused;
  - determinism across chunk boundaries;
  - the download plan, resume and chunk files.
