# T21 Longer history, point-in-time universe, rolling periods: design (waiting for owner)

Status: design only, written 2026-11-30. T18 depends on it (DECISIONS D34). No code until the owner answers the open questions at the end.

## Goal

Give swing research enough trades, without choosing stocks in hindsight:
- **Universe:** the stocks that were in the **Nifty 100** on each date, not today's 12 large caps.
- **History:** daily history back to 2010 for every stock that was a member at any time since then.
- **Stability:** a strategy must hold up year by year, not only on average.

**Why it matters.** On 12 stocks, `swing_vcp` would likely give under 10 trades in the 6-month holdout. The Nifty 100 should give roughly 50 to 150, enough for the 30-trade holdout bar. That's a rough guess: 1 to 3 breakouts per stock per year. The first data step measures the real figure by counting signals only, not P&L.

## Facts checked on Kite (2026-11-30)

| Question | Answer |
|---|---|
| How far back do day candles go? | 2000-01-03 for RELIANCE and NIFTY 50; 2005 for ITC |
| Are day candles adjusted for splits and bonuses? | Yes. No jump at RELIANCE's 1:1 bonuses on 2017-09-07 and 2024-10-28, or at ITC's 2016 bonus |
| How far back do 1-minute candles go? | At least 2016 (full January 2016 sessions) |
| Are renamed stocks still served? | Yes, under the new symbol (ZOMATO is now ETERNAL; the old symbol is gone) |
| Are merged or delisted stocks served? | **No.** HDFC (merged into HDFCBANK in 2023) and MINDTREE (merged into LTIMindtree) are not in Kite's instrument list |

The last row is the main limit. A Kite-only universe drops every stock that later merged or was delisted. That is survivorship bias, the very thing T21 exists to remove. This design measures the gap and gives a way to close it (open question 2).

## Universe membership

**The file.** Membership is kept in `config/universe/nifty100.csv`, one row per stint in the index. These rows only show the format; their dates are not checked:

```
symbol,kite_symbol,from,to,note
HDFC,,2010-01-01,2023-07-12,merged into HDFCBANK
ZOMATO,ETERNAL,2024-06-28,,renamed 2025
RELIANCE,RELIANCE,2010-01-01,,
```

- `kite_symbol` is today's Kite trading symbol. It's empty when Kite doesn't serve the stock any more.
- `to` is empty for current members.
- `from` is the first trading day of membership; `to` is the last.

**Where it comes from.** The Nifty 100 is the Nifty 50 plus the Nifty Next 50. NSE Indices publishes a press release for every change to both: two scheduled rebalances a year, plus replacements after mergers and delistings. The file is built backwards:
1. Start from today's member list (niftyindices.com publishes it as a CSV).
2. Undo each published change, newest first.

That's about 35 rebalances since 2010, plus perhaps 20 ad hoc changes. It's manual work, done once, then one update every six months. The owner picks the source in open question 1.

**Checks** (`trademind universe check`):
- Every date has 100 members. Within 5 sessions of a change, 98 to 102 is allowed, to absorb transition timing.
- No symbol has overlapping stints.
- Every `kite_symbol` exists in today's Kite instrument list.
- The report shows the share of member-days with no data, by year.

**How the engine uses it.**
- On session t, a strategy may signal only for symbols that are members on t. The view and the strategy don't see membership; the runner filters symbols before calling the strategy.
- A position held when its stock leaves the index runs on until its own exit rules close it. There is no forced exit.
- History for warmup is loaded for every symbol regardless of membership, so a stock that joins on day t already has its 252-day features.

**Indices** (NIFTY 50, NIFTY BANK) stay in the instrument config for intraday and the market-regime tag. They aren't part of the swing universe.

## History

**Daily** (`data/bars/day/`, from T18):
- **Range:** download every member with a `kite_symbol`, from 2009-01-01, so warmup is ready by 2010.
- **Size:** about 130 symbols × 4,200 sessions. That's small: a few MB in total, and minutes to download at Kite's 2,000 days per request.
- **New corporate actions:** Kite adjusts history, so a symbol is downloaded again in full whenever the jump check or Kite's corporate actions show a new action. `config/corporate_actions.yaml` is not applied to the day store (T18).

**1-minute history: deferred.** Extending 1-minute data back to 2016 for 100 stocks means:
- about 3.5 GB of storage;
- about 4 hours of downloading;
- the same 15:14 problem from August 2026 onwards.

Intraday stock work is stopped (D33), so this waits until a new intraday spec is approved. The card's first bullet stays open under that condition.

## Research and holdout windows for swing

| Split | Window | Note |
|---|---|---|
| Warmup | from 2009-01-01 | features only, no signals |
| Research | 2010-01-01 .. 2026-04-30 | about 16 years |
| Holdout | 2026-05-01 .. 2026-10-31 | fixed (D29), unchanged |
| Forward | from 2026-11-01 | evening paper runs (T18) |

## Rolling stability

The scoreboard already has `--by quarter`. Add `--by year`.

**Proposed new gate condition** (PLAN 9.3, needs a spec change, open question 3):
- Count the research years with at least 10 trades.
- In at least **two thirds** of them, net expectancy after costs must be above 0.
- The gate report lists every year's figures, so a strategy that made all its money in 2020 is visible.

## Ledger

`Hypothesis` is keyed on strategy, version, timeframe and parameter hash. Testing the same rules on a different universe tests a different hypothesis, and today the ledger wouldn't see the difference.

**Proposal:** add a `universe` field. The Nifty 100 file's id is its path plus a content hash. Old ledger lines read as `universe: "config-12"`. Bonferroni then counts one extra hypothesis per universe tried.

Changing the membership file (corrections, the six-monthly update) changes the hash. Earlier research runs then no longer match for `validate`. That's deliberate: a corrected universe means re-running research before any holdout look.

## Tests

- **Membership:**
  - parse the file;
  - members on a date;
  - a stint's `from` and `to` are both included;
  - the overlap check fails;
  - the 100-member check, with the transition tolerance.
- **Runner:**
  - a non-member gets no signal, even when the rules fire;
  - a stock that leaves keeps its open position until its normal exit;
  - a joining stock has full features on its first day.
- **Ledger:**
  - two universes give two hypotheses;
  - old lines read as `config-12`.
- **Scoreboard:** `--by year` on hand-built trades.
- **Gate:** the stability condition on hand-built yearly results: pass at 2/3, fail below. Years with fewer than 10 trades are ignored.
- **Coverage report:** the missing member-day share on a small hand-built universe.

## Size

About 300 lines of code and 250 lines of tests, plus the membership file. The membership file is the bulk of the effort.

## Open questions for the owner

1. **Membership source.** Rebuild Nifty 100 history from NSE Indices press releases, by hand, once? Or use a paid point-in-time dataset (none is budgeted; the ceiling is Rs 10,000 a month)? **Recommendation:** press releases. The file is reviewed by you and committed, and every row cites its press release date.
2. **Survivorship gap.** Kite doesn't serve merged or delisted stocks, probably 15 to 25 of the roughly 130 names since 2010.
   - (a) Accept the gap. Report it, and require at least 90% of member-days to have data.
   - (b) Fill it from **NSE bhavcopy** archives: free daily end-of-day files for every listed stock, going back decades. These are unadjusted, so they need NSE's corporate action records too. This adds a downloader and an adjuster, with no new Python dependency.

   **Recommendation:** start with (a) and measure. Do (b) only if the gap is over 10% of member-days, or if it falls unevenly. For example, if it's mostly in 2010 to 2015, early years would be biased towards survivors.
3. **Stability gate.** Add the "positive in at least two thirds of years with 10+ trades" condition to PLAN 9.3? It makes the gate stricter, not looser.
4. **Universe in the ledger.** Add the `universe` field to hypotheses (PLAN 9.2 / D29 change), so Bonferroni counts universe changes?
5. **1-minute extension.** Confirm it's deferred until a new intraday spec exists.
