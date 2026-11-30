# T18 Swing engine and `swing_vcp`: design (waiting for owner)

Status: design only, written 2026-11-30 after the intraday research gate failed (DECISIONS D33).
- **Answered (D34):** questions 1 and 2. Swing uses Kite day candles, and is tested on a point-in-time Nifty 100 universe from T21.
- **Answered (D35):** questions 3 to 6, as recommended. Question 4's reject reason reuses the existing `entry_through_stop`; only `PERIOD_END` is new.
- **Approved for build.**

## Goal

Test `swing_vcp` (STRATEGIES D.1) on daily bars, using the same rules for honesty as the intraday work:
- the same journal, metrics, ledger and promotion gate;
- the same fixed holdout window (D29);
- the same paper-only broker rules.

Swing is next because the cost per R is lower:
- **Intraday:** costs were 0.15R to 0.19R per trade on real data.
- **Swing:** a delivery round trip costs about 0.3% of notional, including slippage, STT and DP charges. Stops are typically 4% to 8% away, so cost should come to about **0.05R to 0.10R** per trade.

## What changes and what does not

- **The intraday core stays as it is.** `backtesting/session.py`, `paper_broker/broker.py`, `risk_engine/engine.py` and `strategy_engine/view.py` are not changed. They assume one session with a square-off, and swing positions live for days.
- **Swing gets its own small daily simulator.** It lives in a new package, `services/swing/`. It reuses:
  - the cost functions (`compute_costs`, `slippage_fraction` for `EQ_DELIVERY`);
  - `RiskEngine.size` and `RiskEngine.evaluate`, called with a swing risk config;
  - the `Trade` model, the journal, the metrics, the ledger and the validation code.
- **The intraday instances are unaffected.** Their scoreboards and ledger lines don't change.

## Data

`swing_vcp` needs a long warmup:
- `high_252` and `low_252` need 252 sessions;
- `sma200[t-20]` needs 220;
- the base window adds 65.

That's about **270 sessions (13 months) before the first possible signal**. The 1-minute store starts at 2024-11-01, so a research year starting 2025-05-01 would have only about 120 sessions of warmup. Daily bars must come from further back.

**Proposal:**
- **Download.** Download Kite **day** candles (`interval=day`, up to 2,000 days per request) into a separate store, `data/bars/day/`.
- **Range.** Download as far back as Kite serves them for the 12 symbols (first check: 2010 onwards).
- **Validation.** `data validate --interval day` runs the same checks: overnight jumps over 20%, corporate actions, gaps.
- **Cross-check.** Where both stores exist (2024-11 onwards), each daily OHLC must match the day aggregated from 1-minute bars:
  - open, high and low within one tick;
  - volume within 1%;
  - close may differ, because NSE's official close is a weighted average of the last 30 minutes, not the last trade. The mismatch is reported, not failed.

  **As built (2026-11-30), after the first run on real data:**
  - **Complete sessions only:** a day is compared only if its 1-minute data runs to 15:29. Stock minute candles end at 15:14 from 2026-08-03, so a high or low made after 15:14 is missing from the aggregate.
  - **Volume, one-sided:** daily volume was never below the 1-minute sum, but usually 0.5% to 3% above it, because the pre-open and closing sessions aren't in minute candles. The check fails only if daily volume is more than 1% *below* the sum.
  - **Prices, by share:** open, high and low agreed within a tick on over 99% of complete days. They fail only on more than 2% of days.
  - **Result:** all 11 symbols with both stores pass.
- **This departs from D2** ("every timeframe derived from 1-minute"). It needs the owner's approval (open question 1).

**Corporate actions.** Kite's day candles are **already adjusted**. Checked 2026-11-30: there is no jump at RELIANCE's 1:1 bonuses on 2017-09-07 and 2024-10-28, or at ITC's 2016 bonus. So `config/corporate_actions.yaml` entries must **not** be applied to the day store, because that would adjust twice. The jump check still runs, and any flagged jump is investigated, not auto-adjusted.

Kite re-adjusts its whole history after each new split. So when a symbol gets a new corporate action, its day file is downloaded again in full, not appended to.

**The 15:14 change does not affect swing.** The daily candle has NSE's official close, whatever happens in the last 15 minutes.

## Daily features (`services/swing/features.py`)

These are computed per symbol on the day frame. Every value at row t uses rows up to and including t only:
- `sma50`, `sma150` and `sma200` of the close;
- `high_252` and `low_252`;
- `vol_sma50`.

Each feature gets a causality test (PLAN 5.4): change every row after t, and the value at t must not change.

## Strategy (`services/strategy_engine/swing/swing_vcp.py`)

- **Rules:** exactly STRATEGIES D.1 v1. The zigzag is a pure function over the window (`zigzag(high, low, thr) -> (swings, pivot)`) and is tested on its own.
- **Interface:** the strategy gets the day frame up to t and returns zero or one `Signal` per symbol per day, with `timeframe="day"`. Its instance id is `swing_vcp@day`.
- **Features logged with each signal:** `n_contractions`, `depths`, `pivot`, `breakout_vol_ratio`, `risk_pct`, `dist_from_high_252_pct`, `sma50`.

## Simulator (`services/swing/engine.py`)

The simulator steps over sessions t = first .. last. On each session t it does five things, in this order. For each open position:
1. **Stop.**
   - If `open[t] <= stop`, exit at `open[t]` (gap).
   - Otherwise, if `low[t] <= stop`, exit at `stop`.
   - Reason `STOP`.
2. **Pending rule and time exits.**
   - If the position was marked to exit at this open (close below `sma50`, or `max_hold_days` reached), exit at `open[t]` with reason `RULE` or `TIME`.
   - Steps 1 and 2 are checked against the same open price. If both apply, the stop wins.
3. **Pending entries.** Fill at `open[t]`, with entry slippage, unless `open[t] <= stop`; then the entry is cancelled with `GAP_THROUGH_STOP`, and the closed reject set gains one value (open question 4).
4. **New signals.** Evaluate the strategy on the close of t. Approved signals queue an entry for the open of t+1.
5. **Exit marks.** For positions still open, check `close[t] < sma50[t]` (mark `RULE`) and the holding days (mark `TIME`). The marked position exits at the open of t+1.

**Sizing and risk.**
- **Sizing:** `RiskEngine.size(close[t], stop, instrument)`, with the stock segment `EQ_DELIVERY`.
- **Risk config:** `RiskEngine.evaluate` runs with a separate `swing.risk` block, using the existing fields only:
  - `risk_per_trade_inr: 1000`, the same 1R as intraday;
  - `max_notional_inr: 500000`;
  - `max_open_positions: 5`, the portfolio-wide cap (open question 3);
  - `max_trades_per_day: 3`;
  - `max_consecutive_losses` and `daily_loss_limit_r`, which are effectively off for swing (open question 3).
- **Fills:** exits use `low` and `open` only, so no intraday path is needed.

**Costs.**
- **Fees:** `compute_costs("EQ_DELIVERY", ...)`.
- **Slippage:** 5 bps per side (`costs.yaml`).
- **DP charges:** Zerodha charges a depository fee of about Rs 15.93 per scrip per sell day. PLAN 7 does not have it (open question 5).

**Run boundaries (D29).** A research run ends before the holdout starts. A position still open at the run's last session is closed at that session's close, so no holdout bar is ever read. This needs an exit reason (open question 4). A holdout run reads warmup data from before the holdout, but takes signals only inside it.

**Trade fields.**
- `entry_ts` and `exit_ts` are 09:15 IST on the fill day for open fills.
- A stop fill inside the day is stamped 15:30 that day. The exact minute is unknown from daily bars.
- `holding_days` goes into the trade's context.
- MFE and MAE are measured from daily highs and lows.
- The trap diagnostics (PLAN 9.5) don't apply and are left empty.

## Gate, ledger and scoreboard

- **Ledger.** Every research run records `Hypothesis("swing_vcp", "v1", "day", params_hash)`. Bonferroni counts swing together with the intraday hypotheses.
- **Validation.** `trademind validate --instance swing_vcp@day` uses the same gate. The day-block bootstrap groups trades by **entry day**. Trades that overlap in time are still correlated, which is a known limit noted in the report.
- **Session coverage.** Uses the day store's sessions.
- **Scoreboard.** `--by quarter` and `--by year`. `--by market_regime` uses a daily regime tag on NIFTY 50: the same trend template (`close > sma50 > sma200`, etc.) gives `BULL`, `BEAR` or `SIDEWAYS`. The intraday `time_bucket` doesn't apply.

**CLI.** `trademind backtest` picks the swing simulator when the selected instances have `timeframe: day`. Mixing day and minute instances in one run is refused. `validate` dispatches the same way.

## Forward paper

Swing doesn't need the tick stream. The plan is `trademind swing paper --day YYYY-MM-DD`, run each evening after about 18:00 IST, once Kite's day candle is final:
1. Download today's day candle for every symbol.
2. Run steps 1 to 5 above for today.
3. Store open positions and pending entries in a new journal table, `swing_positions` (an Alembic migration).
4. Send a Telegram summary of the day's entries, exits and open positions.

**Parity:** the paper run uses the same code path and data as the backtest, so a `paper check`-style replay must give identical trades. Execution drift (paper check section 4) can't be measured without real fills. That's a known limit: paper swing proves only the bookkeeping, not the fill model.

**Morning task:** the 08:45 task isn't needed for swing. One evening task does it all.

## Tests (written before the code)

- **Zigzag:** hand-built highs and lows that give 0, 2, 4 and 5 contractions; an unfinished final pullback; ties at the window maximum.
- **Each D.1 condition:** one negative test per condition (1-8), each failing only that condition, in line with T22.
- **Trigger:** close above the pivot with enough volume fires; just below the pivot, or with volume 1.49x, doesn't.
- **Entry and stop:**
  - the entry fills at the next open;
  - a gap through the stop cancels the entry;
  - the risk check skips at 8.01% and takes at 8.00%.
- **Exits:**
  - a gap stop exits at the open;
  - an intraday stop exits at the stop price;
  - the sma50 exit fills at the next open;
  - the 40-day time exit;
  - stop and rule on the same open: the stop wins.
- **Costs:** the EQ_DELIVERY vector from PLAN 7, plus slippage, on a round-number trade.
- **Run boundary:**
  - a research run never reads a bar on or after `holdout_start` (the source is wrapped to raise);
  - an open position is closed at the last research close.
- **Features:** causality tests for every daily feature.
- **Determinism:** the same run twice gives the same trades.
- **Day data:** the cross-check against 1-minute aggregates, on a hand-built day.
- **Guardrails:** `test_no_order_code.py` still passes. No new dependencies.

## Size

About 600 lines of code and 400 lines of tests, plus one migration and a new `swing` config block. Build order:
1. day data;
2. features;
3. zigzag and strategy;
4. simulator;
5. runner, CLI and ledger;
6. paper.

## Open questions for the owner

1. **Answered (D34): day candles.** Daily data source: should swing use Kite day candles (going back years), stored separately and cross-checked against 1-minute aggregates where they overlap? The alternative is daily bars built only from 1-minute data. That keeps D2 but gives only 2 years, which isn't enough warmup plus a research year. **Recommendation:** day candles. Record as an exception to D2.
2. **Answered (D34): option (a), with T21 next.** Sample size, the real risk: a VCP breakout is rare: plausibly 1 to 3 per stock per year on 12 large caps.
   - **Research:** 10+ years of history gives perhaps 100 to 300 trades.
   - **Holdout:** the 6-month window (2026-05-01..2026-10-31) may give **fewer than 10**, and the gate needs 30 (`min_holdout_trades`). With today's universe, the gate is likely **unreachable for swing**, whatever the edge.

   Choices:
   - (a) A wider universe, such as the Nifty 100, which needs a point-in-time member list (T21) to avoid survivorship bias.
   - (b) Accept that the gate can't pass on 12 stocks, and treat this as a research-only look.
   - (c) A swing-specific holdout spec.

   **Recommendation:** (a), with T21 designed next. Option (c) would weaken D29.
3. **Portfolio limits.** `max_open_positions: 5` across all swing positions; 1R = Rs 1,000; notional cap Rs 5 lakh per position, so up to Rs 25 lakh deployed at once. Are these the right placeholders for paper? The per-day loss rules (`max_consecutive_losses`, `daily_loss_limit_r`) are intraday ideas. Should they be off for swing?
4. **New closed-set values (PLAN 4.5 and 6).**
   - Exit reason `PERIOD_END`, for positions closed at the end of a run.
   - Reject reason `GAP_THROUGH_STOP`, for entries cancelled because the open is at or below the stop.

   Both need a PLAN change. The alternative is to reuse `TIME` and `INVALID_INPUT`, which would hide what happened.
5. **DP charges.** Add the depository charge (about Rs 13.5 + GST per scrip per sell day) to PLAN 7 and `costs.yaml` for `EQ_DELIVERY`? It's about 0.016R per trade at 1R = Rs 1,000. It's small, but it's real.
6. **D.1 details** that STRATEGIES leaves open; the design above assumes these:
   - The risk check (`max_risk_pct`) uses `close[t]`, but the fill is at `open[t+1]`. R is measured from the actual entry to the stop, as intraday.
   - `max_hold_days` counts sessions from the entry day, with the entry day as 1.
   - The sma50 exit isn't checked on the close of the entry day itself. It is from the next day on.
   - No new signal for a symbol while a position or pending entry exists (`POSITION_EXISTS`).
