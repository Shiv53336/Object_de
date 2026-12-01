# T28 Record live market data: design (approved, D48)

Status: approved by the owner 2026-12-01 with all five recommendations (D48). Written after D47 (the last daily open-interest candidate failed its holdout).

## Why

Nineteen tests on price, volume and end-of-day open interest found no edge after costs (D33, D41-D47). Some information has never been tested because no history of it exists, from Kite or free from NSE:
- **The order book**, 5 levels deep;
- **who was aggressive**: buy against sell volume, the "delta";
- **intraday open interest** in index options.

Kite streams all three live. The only way to test them is to record them ourselves, starting now. A market day not recorded is lost for good.

## What gets recorded

| File (per day) | What | How often | For which instruments |
|---|---|---|---|
| `stocks_1m.parquet` | per-minute summary per stock: OHLC, volume, **buy volume and sell volume** (estimated, see below), total buy and sell quantity waiting in the book (last and average), best bid and ask, spread, number of ticks | each minute | Nifty 100 members today that trade in F&O (about 95) |
| `depth_10s.parquet` | full 5-level book: price, quantity and orders on each side | a snapshot every 10 seconds | the same stocks |
| `options_1m.parquet` | per option: last price, best bid and ask, volume, **open interest** | each minute | NIFTY nearest weekly and next expiry, BANKNIFTY nearest monthly, strikes within ±20 of at-the-money (about 240 options) |
| `index_1m.parquet` | NIFTY 50 and NIFTY BANK per-minute OHLC, plus their near-month futures with OI | each minute | 4 instruments |
| `meta.json` | instruments, expiries, strikes subscribed, reconnects, gaps, tick counts | at the end of the day | |

The **strike list** is chosen at 09:15 from the index's opening price and kept for the day. If the index moves more than 10 strikes, the strikes around the new price are added and the change is logged.

**Recording hours:** 09:00 to 15:40. That covers the pre-open (09:00-09:08) and, from 2026-12-07, the closing auction (15:30-15:40, D37).

## Buy and sell volume (delta): how it is estimated

Kite's stream sends **snapshots** (about one a second per instrument), not every trade. So delta can only be estimated:
1. **New volume:** each tick, `new_volume` = the change in the day's traded volume since the previous tick.
2. **Who traded, by the quote:**
   - if the last price is at or above the best ask of the previous snapshot, the new volume counts as **buying**;
   - if it is at or below the best bid, **selling**.
3. **Otherwise, by the tick rule:**
   - a price up from the previous last price counts as buying;
   - a price down counts as selling;
   - unchanged keeps the previous side.
4. **Kept for checking:** the share of volume classified by the quote and by the tick rule is stored each minute, so the quality of the estimate is visible.

This is the standard approach (the Lee-Ready algorithm on snapshots). It is noisier than exchange trade-by-trade data, which NSE sells and Kite does not provide.

## How it runs

- **The command:** `trademind record` starts at any time after `trademind login`, runs until 15:40, then writes `meta.json` and stops.
- **No orders:** read-only, like the paper engine. It uses the existing `KiteTickStream` in full mode, with its own WebSocket connection (Kite allows 3 per API key), so it can run next to `trademind paper run`.
- **Size:** about 340 instruments, well under Kite's 3,000 per connection.
- **Saving:** every 5 minutes, atomically to `data/live_recorded/<date>/`. A crash or a closed laptop loses at most 5 minutes, and a restart carries on into the same day's files.
- **Gaps:** a stalled stream (no ticks for 30 seconds during market hours) is logged and counted in `meta.json`. The recorder does not fill gaps: a missing minute stays missing, so tests know about it.
- **Storage:** an estimated 10 to 20 MB a day, about 1 to 1.5 GB for 3 months. Each morning `trademind record` refuses to start if less than 1 GB is free, and says so.
- **Kept apart:** the data stays outside `data/bars` (D30's rule that research stores never mix). Nothing in research reads it until a test is specified.

## What the owner does each market day

1. Laptop on, online and plugged in by 09:00.
2. `trademind login` (the Kite token expires daily).
3. `trademind record` (or one command that runs both `paper run` and `record`, if wanted).
4. Leave it until 15:40.

Missing a day costs only that day. An optional Windows Task Scheduler entry can start `record` at 09:00 if the login was done.

## What it will let us test (later, each with fixed rules first)

- **Breakouts with and without delta.** Does a 15-minute breakout with strong buy delta carry further than one without? Intraday price breakouts alone lost before costs (D33, D44).
- **Book imbalance at levels.** When price reaches a strong support level (T26 step 4), does heavy bid quantity predict a bounce?
- **Pulled liquidity.** Large orders that disappear just before price arrives: the "spoof" and "trap" ideas (backlog T27).
- **Intraday OI shifts.** Put writing building at a strike during the day, a rising PCR in the first hour, the walls moving. Daily PCR alone did not help (D46 B).

**Earliest first test:** about 40 recorded days, 2 months. A strong effect would show by then; a subtle one would need 6 months or more. Every test is a hypothesis in the ledger and goes through the same gate.

## Tests (written before the code)

- **Delta:** hand-made tick sequences for a trade at the ask, at the bid, mid-quote by the tick rule, and unchanged price; volume resets; duplicate ticks.
- **Minute summaries:** OHLC, volumes and book averages from a hand-made tick stream; minutes with no ticks are absent, not zero.
- **Depth snapshots:** taken every 10 seconds from the latest tick per stock; stale ticks (older than 30 seconds) are marked.
- **Strike selection:** at-the-money from the opening price; adding strikes after a 10-strike move; expiries from the instrument dump (D30's expiry table).
- **Saving:**
  - a restart in the middle of the day appends without duplicates;
  - the atomic write survives a simulated crash;
  - the disk-space check refuses below 1 GB.
- **Guardrails:** `test_no_order_code.py` still passes; no new dependency.

## Size

About 400 lines of code and 300 lines of tests, in 2 days. The first real recording can be the next market day after the owner approves and the tests pass.

## Open questions for the owner

1. **Stocks.** Record the ~95 Nifty 100 stocks that trade in F&O (today's list)?
   - **Recommendation:** yes. These are the stocks the intraday tests used, and they have OI.
2. **Options.** NIFTY (nearest weekly and next expiry) and BANKNIFTY (nearest monthly), ±20 strikes?
   - **Recommendation:** yes. These two carry most of India's option volume.
3. **Depth frequency.** Every 10 seconds?
   - **Recommendation:** yes. Every second would be about 10 times the disk (about 150 MB a day) for little extra information at these test horizons.
4. **How it starts.** By hand each morning after login, or a Task Scheduler entry?
   - **Recommendation:** by hand at first, a scheduled entry once it has run cleanly for a week.
5. **Run with paper?**
   - **Recommendation:** record only. No strategy is live; paper runs can start again when a strategy earns it.

## As built (2026-12-01)

- **Code:**
  - `services/recording/`: `delta.py` (the classifier), `recorder.py` (minutes, depth, saving, stalls, `meta.json`), `select.py` (instruments and strikes), `stream.py` (raw full-mode ticks, adding strikes mid-day);
  - the `trademind record` command.
- **Connection test, 2026-12-01 15:55-15:57 IST, after the close:**
  - instruments: 96 stocks, 2 indices, 2 index futures;
  - options: 164 NIFTY (41 strikes x call and put x 2 expiries) and 82 BANKNIFTY, picked from the index price;
  - data: 5,209 ticks, all four files written, 0 stalls.
  - The files were deleted afterwards so they cannot be mistaken for a market day.
- **Empty book levels:** Kite reports empty depth levels with price 0, so a best bid of 0 means no bid (as after the close). The minute summaries treat 0 as missing; the raw depth snapshots keep Kite's values.
- **Tests:** 10 in `tests/test_recording.py`.

