# Decisions log

The owner asked for the build to be completed end to end, with design decisions taken in the project's best interest. Each decision is recorded here with its reason, so any of them can be revisited.

| # | Date | Decision | Why | Revisit when |
|---|---|---|---|---|
| D1 | 2026-11-16 | Research core before live plumbing | Learn whether any setup has an edge before building infrastructure around it | - |
| D2 | 2026-11-16 | 1-minute base data; every timeframe derived from it | One stored resolution, accurate fills, timeframe becomes a testable parameter | - |
| D3 | 2026-11-16 | Journal on PostgreSQL in Compose, SQLite locally and in tests | Production-grade where it runs, zero setup on a laptop | - |
| D4 | 2026-11-16 | Index trades simulated as a future tracking spot; options later | Realistic costs now; options need data that must be archived first | Options design (T20) |
| D5 | 2026-11-16 | Index futures risk unit Rs 7,500 per R, notional cap Rs 25 lakh | One Nifty lot is ~Rs 18 lakh notional; Rs 1,000 per R could never size it | Owner sets real capital |
| D6 | 2026-11-17 | Kite access is read-only by construction (allowlisted client) | Makes accidental order calls impossible, not just untested | Live execution gate (Phase 14) |
| D7 | 2026-11-17 | Manual daily Kite login, no stored password or TOTP automation | Credentials never sit on a server | - |
| D8 | 2026-11-17 | Live runner reuses the backtest engine step by step; parity proven by replay | Paper results then mean the same as backtest results | - |
| D9 | 2026-11-17 | Live journal written at the close, not continuously | Simpler and parity-safe; a mid-day crash loses only that day's paper trades | After first month of live paper |
| D10 | 2026-11-17 | Live features from the last 30 sessions; day context from full history | Same values as the backtest at a fraction of the compute | - |
| D11 | 2026-11-17 | All six intraday strategies enabled on 5 and 15 minutes (first-half-hour: 5 only) | More evidence per day; the trial count makes the gate stricter accordingly | Gate results |
| D12 | 2026-11-17 | Promotion gate: bootstrap lower bound with Bonferroni over research trials, max two holdout looks per version | Many variants must not manufacture a false winner | - |
| D13 | 2026-11-17 | Synthetic volume rises with the size of each minute's move | Exercises relative-volume features; still no edge by construction | - |
| D14 | 2026-11-17 | LLM: AWS Bedrock, Haiku-class for routine tagging, Sonnet-class for reviews | Matches the blueprint and the owner's AWS stack | Cost or quality data |
| D15 | 2026-11-17 | News: free sources first (RSS feeds, NSE corporate announcements) | No cost until news proves useful in the scoreboard | If news tags show value |
| D16 | 2026-11-17 | Daily Kite login through Telegram: the bot sends the link, the owner pastes back the redirect URL | Works from a phone with no public endpoint on the server | - |
| D17 | 2026-11-17 | AWS: one t4g.medium in ap-south-1, default VPC, no inbound ports, SSM only, Elastic IP, encrypted EBS/S3, budget alert | Blueprint section 14 at the smallest sensible size | Load or reliability data |
| D18 | 2026-11-17 | Scheduling with systemd timers on the instance (08:40 weekdays, backup 20:00) | Fewer moving parts than EventBridge plus SSM Run Command | - |
| D19 | 2026-11-17 | Research layer off by default; enabled by filling Bedrock model ids and prices in settings.yaml | Model ids differ by account and region; no guessed ids in config | - |
| D20 | 2026-11-17 | Hard monthly LLM budget (default $15) enforced in code before every call; every call's tokens and cost journalled | Cost cannot run away unattended | Actual spend |
| D21 | 2026-11-17 | Weekly review proposals capped at two in code and written to files only | Keeps the trial count honest; the owner decides | - |
| D22 | 2026-11-17 | Setup judge (T14) deferred until a news feed exists | With only price features the judge would repeat what the rules already know | After T16 |
| D23 | 2026-11-17 | Market regime: rule-based label from the market symbol's session-start trend and volatility | Explainable, no lookahead; becomes a scoreboard dimension (`--by market_regime`) | After enough paper trades per regime |
| D24 | 2026-11-17 | Dashboard as one static page served by the API, not a separate Next.js app | No build chain or extra service; the token stays in the browser session; reached through the SSM tunnel | If several people need access |
| D25 | 2026-11-17 | Ops agent: Claude Code headless on Bedrock, started by a GitHub Actions workflow on a self-hosted runner (separate `agent` user, OIDC Bedrock-only role, no push rights) | Remote Control needs a claude.ai login, not Bedrock; Actions gives a queue, logs and a PR review gate with no inbound ports | If a second machine is added for the agent |
| D26 | 2026-11-17 | Owner's ceiling Rs 10,000/month all-in: the ops agent runs on Claude Pro first; Bedrock only as a fallback capped at $20/month; AWS budget alarm $60 | Max (from Rs 11,999) alone exceeds the ceiling; Pro is a flat fee and the caps make overspend impossible rather than merely alerted | If Pro limits block testing every week |
| D27 | 2026-11-17 | Paper-day replays (`trademind paper check`) may read a holdout-period day only when that day already has a finished live paper run; replays use a throwaway journal and are never stored or logged as trials | The live run already saw that day, so a same-day replay adds no selection information; it verifies parity and data quality | Never |
| D28 | 2026-11-17 | Local-first testing on the owner's Windows laptop (`docs/TESTING.md`) before the server; CI runs on Linux and Windows | The owner wants thorough initial testing and will run the laptop on market days; Windows CI keeps the laptop path from rotting | When testing moves to the server |
| D29 | 2026-11-23 | Honest statistics, after the 2026-11-23 review: the holdout is a fixed window (2026-05-01..2026-10-31); each strategy gets 2 looks per window across all versions, timeframes and parameters; looks and distinct hypotheses are kept in a git-tracked ledger (`ledger/`); Bonferroni counts distinct hypotheses on real research data across all strategies; the bootstrap resamples trading days; `validate` needs real data, a matching research run (version, parameters, config) and 90% session coverage, and refuses before reading holdout data | An open-ended holdout, per-version budgets, machine-local counters and per-run trial counts let the same data be looked at repeatedly and made results look stronger than they are | Only with a new holdout window, recorded here |
| D30 | 2026-11-23 | Live reliability and data integrity, after the 2026-11-23 review: a stalled tick stream stops the engine from processing empty minutes and gap-fills from Kite candles, alerts after 10 minutes with no data and records the gap in the run; runs end as `done`, `stopped`, `crashed` or `superseded`, and only `done` days count; live, synthetic and exchange bars live in separate stores with atomic writes; best bid/ask is captured and paper check reports execution drift; corporate actions are flagged (overnight jumps over 20%) and adjusted on read from `config/corporate_actions.yaml` | Silent empty minutes, half-written files, mixed data sources and unadjusted splits all make paper results look different from what really happened, and fixed slippage hides how fills would really go | After 40 forward paper days, or if drift exceeds 0.05R |
| D31 | 2026-11-23 | Ops agent privilege separation: Claude runs on the self-hosted runner with a read-only token and hands back a git bundle; a GitHub-hosted job runs the tests on it, and a separate GitHub-hosted job runs only main's `publish.sh` to push an `agent/*` branch and open a PR. The Bedrock fallback is off by default (`AGENT_BEDROCK_MONTHLY_USD` 0, no Bedrock access in the role); above 0, an AWS Budgets action attaches a deny policy at 100%. AWS budget $45. Supersedes the caps in D26 | A write token on the machine Claude controls let the agent push anything; the code-side cap failed open on a damaged ledger and was only a soft limit | If a second machine is added for the agent |
| D32 | 2026-11-23 | Project charter (`CHARTER.md`): the decision date is 2027-03-31, with phase gates on 2026-12-15 (real-data research) and 2027-01-15 (holdout). T18 (swing) is next; T11 dropped; T14, T16 and T20 deferred; the weekly AI review (T15) paused until something passes the gate | Without dates and pass/fail criteria the project could keep adding features without ever answering whether any strategy beats its costs | On the decision date |
| D33 | 2026-11-30 | Charter phase 1 (real-data research) **failed**: no intraday instance reached gross expectancy above 2x its cost per trade with at least 100 trades. Intraday stock work stops; no instance goes to the holdout, so no holdout looks are used; no parameters were changed. Next is T18 (swing), design first. NIFTY 50 lot size set to 65 from Kite | Research period 2025-05-01..2026-04-30 on Kite 1-minute candles (runs `3a2af2d1`, `e1ddc95e`, `07b23d4c`, ledger lines 1-11; a repeat run matched exactly). Best gross: `orb_momentum@15minute` +0.07R (143 trades) and `@5minute` +0.03R (173), against about 0.16R cost. Fade and reversal strategies lose 0.19R to 0.30R per trade before costs. Costs ran 0.15R to 0.19R per trade | If a new intraday spec is approved; it counts against Bonferroni like any other hypothesis |
| D34 | 2026-11-30 | T18 open questions 1 and 2 (owner): swing uses **Kite day candles** in a separate store (`data/bars/day/`) going back as far as Kite serves them, cross-checked against 1-minute aggregates where both exist; an exception to D2 for the daily timeframe only. Swing is tested on a **wider, point-in-time universe** (Nifty 100 members as of each date), so T21 is designed next and T18 code waits for it. The fixed holdout window (D29) is unchanged | swing_vcp needs about 270 sessions of warmup, and 1-minute data starts 2024-11-01. On 12 stocks the 6-month holdout would give well under the 30 trades the gate needs, whatever the edge; a swing-only holdout rule would weaken D29. Checked on Kite 2026-11-30: day candles go back to 2000 (RELIANCE, NIFTY 50) and are already adjusted for bonuses (no jump at RELIANCE's 2017 and 2024 1:1 bonuses); 1-minute candles go back to at least 2016; merged or delisted stocks (HDFC, MINDTREE) are not in the instrument list | If Kite stops serving adjusted day history, or a better point-in-time source appears |
| D35 | 2026-11-30 | Remaining T18 and T21 questions (owner: the recommendations). **T18:** swing risk block `swing.risk` (1R Rs 1,000, Rs 5 lakh per position, 5 open positions, 3 new entries a day, per-day loss rules off); new exit reason `PERIOD_END` (open position closed at the run's last close, PLAN 5.2a), while a gap through the stop at entry reuses the existing `entry_through_stop`; DP charge Rs 15.93 per sell order added to `EQ_DELIVERY` costs (PLAN 7); the four `swing_vcp` clarifications are written into STRATEGIES D.1 as part of v1. **T21:** Nifty 100 membership rebuilt from NSE Indices press releases, reviewed by the owner and committed; merged or delisted stocks Kite does not serve are measured and accepted while under 10% of member-days (NSE bhavcopy only if more, or bunched in some years); new gate condition 6 (positive expectancy in at least 2/3 of years with 10+ trades, PLAN 9.3); the universe becomes part of a ledger hypothesis (PLAN 9.2); 1-minute history extension deferred until a new intraday spec exists | Each choice either makes the results more honest (stability, universe in the ledger, DP cost, `PERIOD_END` instead of hiding forced exits) or keeps the budget and scope small (press releases, Kite first, no minute extension) | Swing limits when the owner sets real capital; bhavcopy if the gap report says so |
| D36 | 2026-12-01 | **Owner: reopen intraday stock research with a learned filter.** Record every breakout event on the point-in-time Nifty 100 since 2016 with its context, label it by the trade's result after costs (T24), and learn which events to take, tested walk-forward year by year (T25). D33 stands for the six v1 strategies: none goes to the holdout. Every filter T25 tests counts as a new hypothesis for Bonferroni. The holdout window (D29) and the charter dates are unchanged. Swing (T18, T21) continues alongside | Phase 1 tested six fixed rule sets on 12 stocks for one year, about 150 trades each. It could say that they lose, but not in which conditions a setup works or a breakout fails. The owner wants a system that learns from its own outcomes, including false breakouts | T25 finds no filter that beats taking every event after costs, or T25 has not run by 2027-01-31 |
| D37 | 2026-12-01 | **The 15:14 stock close is explained and needs no setting change** (owner confirms by merging T23). From 2026-08-03 NSE ran a Closing Auction Session for F&O stocks: continuous trading 09:15-15:15, auction 15:15-15:35 (SEBI circular 2026-01-16). From 2026-12-07 SEBI's 2026-10-15 revision moves the auction to 15:30-15:40 and continuous trading in all stocks runs to 15:30 again. On a stock session whose last bar is 15:14, the engine's end-of-day rule closes open positions at that bar's close with `SQUAREOFF` (test `test_stock_session_ending_1514_squares_off_at_last_bar`). `squareoff_time` stays 15:20 | One rule for every day, no core change. Zerodha squared off MIS positions in these stocks at 15:12 in that window (15:10 until 2026-08-10), so the model exits about 2 minutes late on about 85 sessions (2026-08-03..2026-12-04). Research periods end 2026-04-30 and are unaffected; holdout days from 2026-08-03 and live paper days before 2026-12-07 are affected | Stock minute candles after 2026-12-07 still end before 15:29, NSE moves the stock close again, or Zerodha's MIS square-off becomes earlier than 15:20 |
| D38 | 2026-12-01 | **Owner approves the T24 design with all six recommendations**: detectors `orb_break`, `range_break` and `prev_day_break`, stocks only, both sides, `5minute` and `15minute`; loose triggers, with the hand-set filters kept as features; the existing exits (level stop, 2R target, 15:20 square-off); label `win = net_r > 0`; scikit-learn for T25 (added when T25 starts); the overnight 1-minute download. **Plus a fourth detector, `retest_break`**, the H02 entry without its hand-set filters. H01 and H02 are not built as fixed strategies and add no ledger lines: H01's rule (`trend_60m` agrees with the side) is a T24 feature, so T25 tests it; H02's entry is `retest_break`. Detector rules: STRATEGIES Part F, v1 | A filter can only skip events, so a different entry (the retest) has to be an event of its own; a different filter (the hourly trend) only needs to be a feature. Testing H01 and H02 separately as well would spend Bonferroni budget twice on the same ideas | T25's result; a new detector is a new Part F entry with owner approval |
| D39 | 2026-12-01 | **Owner: no machine-learning filter. The harness reads charts and discovers its own patterns.** T25 (a trained filter model) is dropped before it ran; scikit-learn is not added. T26 replaces it, in steps the owner checks one by one: (1) swing points on daily charts, a zigzag with a reversal of 2 x ATR14, each pivot stamped with the bar that confirmed it; (2) a small pattern alphabet built from the last few swings (direction, size in ATR, higher or lower high or low), counted over every stock and year with the result after costs; (3) a discovery report with each surviving pattern drawn as a picture. Named textbook patterns are not the goal: the patterns come from the data. Daily charts first, intraday (15-minute) after | The owner wants every strategy to be readable as a chart shape, not a model score. Counting shapes over 10 years and about 170 stocks needs no training, and each pattern is a hypothesis the ledger can count. The risk is luck: thousands of possible shapes, so only patterns that hold on unseen years and the holdout count | Step 2 or 3 shows the alphabet is too fine (patterns too rare to judge) or too coarse (nothing separates) |
| D40 | 2026-12-01 | **T26 step 2, set before any result (owner: go ahead):**
- **Words:** the last 4 swing legs on daily charts. Each leg is its end label (HH, LH, HL or LL) plus its size in ATR14 at its end: 1 under 4, 2 from 4 to 7, 3 over 7.
- **The measuring trade:**
  - side from the move that confirmed the last pivot (long after a confirmed low; short, for information only, after a confirmed high);
  - entry at the next open with slippage, skipped if already beyond the stop;
  - stop at the last pivot, target 2R, close after 20 sessions;
  - the stop comes first within a day;
  - 1R is Rs 1,000, with delivery costs.
- **Universe:** members only, on the confirmation day.
- **Period:** research 2010-01-01..2026-04-30.
- **Use:** descriptive only. Picking patterns is step 3, walk-forward | Fixing the measure before looking stops the outcome from being tuned to flatter a pattern. Daily charts first because costs are about 0.06R a trade there, against about 0.16R intraday (D33) | Step 3 finds the measure itself hides real edges (for example, a 2R target cutting long trends short): that change is a new version, and counts again |
| D41 | 2026-12-01 | **T26 step 3, rules set before the run (owner: go ahead), and its result: FAIL.**
- **Rules (long side only):** for each test year 2016-2026, a word is picked if, among occurrences confirmed more than 45 days before the year, it has 100+ occurrences, mean net R above 0, and is positive in 2/3 of training years with 10+ occurrences. In the test year, every occurrence of a picked word is taken.
- **Pass, on all test years together:** 100+ trades; a day-block lower bound above 0 at Bonferroni k (ledger); positive in 2/3 of years; better than all longs in 2/3 of years.
- **The procedure:** one ledger hypothesis, `pattern_words` v1, ledger line 12.
- **Result:** 1,232 trades, win rate 43.2%, mean net R +0.026, lower bound -0.086 at k=12, positive in 6/11 years, better than all longs in 6/11, max drawdown 53.7R | The "buy the turn after a run of lower highs and lower lows" words were picked in most years (LH1 LL2 LH1 LL2 in all 11), so the shape is stable. But the edge seen in step 2 (about +0.1R) shrank to +0.026R on unseen years and was negative in 2016, 2018 and 2024-2026. That is the luck that step 2 warned about. No parameter was changed after the result | A new version (for example, where the pattern sits against drawn support and resistance, or the market regime) is a new hypothesis and counts again |
| D42 | 2026-12-01 | **T26 step 5 rules, set before the run (owner: go ahead).**
- **Levels:** zones of 2+ swing points (highs and lows together), each touch within 0.5 ATR14 of its neighbour, a zone at most 1 ATR wide, from pivots confirmed by the day and lying in the last 250 sessions.
- **Each occurrence** records `level_touches`: earlier turns within 0.5 ATR of its last pivot, as visible on the confirmation day.
- **Words are split** into `@L` (1 or more touches) and `@-` (none).
- **Unchanged from D41:** picking, embargo, pass rules and the measuring trade.
- **Ledger:** a new hypothesis, `pattern_words+level` | Tests the owner's idea that a turn at a level a trader would draw is worth more than the same shape in empty space. One yes/no split keeps words common enough to judge. **Result: FAIL.** 487 trades, win rate 45.6%, mean net R +0.070 (step 3: +0.026), max drawdown 26.8R (step 3: 53.7R); lower bound -0.079 at k=13; positive in 6/11 years; better than all longs in 7/11; 2024, 2025 and 2026 negative again. The level test barely separates: 72% of swing lows have an earlier turn within 0.5 ATR in the past year, and over all longs mean net R is -0.006 at a level against +0.010 without. Nothing was changed after the result | A stricter level (for example 3+ touches) or a market-trend split is a new hypothesis and counts again |
| D43 | 2026-12-01 | **T26 step 6 rules, set before the run (owner: go ahead with market trend and strong levels).**
- **The rule:** take every long swing-low turn, whatever its shape, when (1) the Nifty 50 closed above its 200-session average on the confirmation day, from stored day candles, and (2) the turn is at a strong level: 2 or more earlier visible turns within 0.5 ATR14, so 3+ touches with this one.
- **Nothing is fitted:** a fixed rule, not a walk-forward pick.
- **Same as D41:** the measuring trade, the test years 2016..2026-04, and the pass checks. "Better than all longs" compares with every long turn, so it asks whether the two conditions add value.
- **Ledger:** a new hypothesis, `pattern_words+trend_strong` | Step 5 showed two weaknesses: 72% of turns counted as "at a level", and every version lost in 2024-2026. A stronger level and a market filter address each one. One plain rule keeps the count of trials, and the room for luck, small. **Result: FAIL, and worse than buying every swing low.**
- **Numbers:** 4,923 trades, win rate 42.0%, mean net R -0.035, max drawdown 231.1R. Lower bound -0.099 at k=14; positive in 4/11 years; better than all longs in only 3/11.
- **What failed:** the market filter and the strong levels together picked worse turns, not better. 2024, 2025 and 2026 were still negative.
- **Nothing was changed after the result** | Owner decides whether daily swing-turn patterns continue (D44) |
| D44 | 2026-12-01 | **Owner: stop daily swing-turn patterns (D41-D43 all failed) and run the same harness on 15-minute charts (option A).** Rules set before the run:
- **Bars:** 15-minute bars from the 1-minute store, 2016-01-01..2026-04-30; Nifty 100 members on the confirmation day. Swings, levels and words are as on daily charts, on the continuous 15-minute series.
- **The measuring trade, intraday:**
  - entry at the next bar's open, only in the same session and in [09:30, 14:30);
  - both sides;
  - stop at the last pivot, target 2R, stop first within a bar;
  - otherwise out at the open of the 15:15 bar, or the session's last close;
  - intraday costs and slippage.
- **Walk-forward:** step 3's rules, each word judged per side, test years from 2019 (3 years to learn first).
- **Ledger:** one hypothesis, `pattern_words` at `15minute` | Intraday shorts are possible, so both sides count. The data is already downloaded and the code is the same, so this costs one test, not a new build. **Result: FAIL.**
- **All occurrences:** 570,161 occurrences, 164 stocks, 2016-2026-04. Every occurrence loses: long gross -0.093R and net -0.183R; short gross -0.006R and net -0.097R. Cost is about 0.09R a trade, the win rate 39.8%, and 60% of trades end at the 15:15 square-off.
- **The walk-forward pick:** 4,990 trades, mean net R -0.061, lower bound -0.113 at k=15, positive in 1/7 years (only 2020, +0.002R), max drawdown 322.8R.
- **Reading:** there is no gross edge to filter. 15-minute swing turns don't carry far enough within the day to pay intraday costs | Owner decides the next direction; backlog T27-T29 |
| D45 | 2026-12-01 | **Confluence voting test, rules set before the run (owner: run it, after a web search on ensembling).**
- **Unit:** every long daily swing-low turn, with the measuring trade of D40.
- **Four signals, one vote each, chosen before any result:**
  1. its word was picked walk-forward for that year (D41 rule, earlier years only);
  2. a strong level (2+ earlier visible turns within 0.5 ATR);
  3. the stock closed above its 50-session average on the confirmation day;
  4. the Nifty 50 closed above its 200-session average.
- **Take the trade** when 2 or more vote yes.
- **Same as D43:** test years 2016..2026-04 and the pass checks.
- **Ledger:** one hypothesis, `pattern_words+votes` | Research on combining signals (alpha combination, Novy-Marx 2015, meta-labeling) says combining helps only when the parts carry some edge and are weakly correlated. Ours are weak and probably correlated, so the expectation is small. It is a cheap, fixed check. **Result: FAIL.**
- **Numbers:** 9,343 trades (65% of all long turns), win rate 43.1%, mean net R +0.003, lower bound -0.052 at k=16; positive in 4/11 years; better than all longs in 3/11; max drawdown 295.7R.
- **Why:** the votes are not selective. The market is above its 200-day average 79% of the time and the stock above its 50-day 56%, so 2 votes come almost for free, and the result is about the same as buying every turn | Owner decides the next direction; backlog T27-T29 |
| D46 | 2026-12-01 | **T29: three open-interest tests, rules set before the run (owner: run all three).**
- **Data:** NSE F&O bhavcopy, condensed per underlying per day (`data/fo/daily.parquet`). Symbols are matched as NSE printed them, so a stock renamed later has OI only under its new name.
- **Corporate actions:** a futures close more than 25% from the day before marks a corporate action, and any window containing one is skipped.
- **A. Long build-up behind the turn** (`pattern_words+oi_buildup`): a daily long swing turn (D40) is taken only if, from 3 sessions before the confirmation day to that day, the stock's near-month futures close rose and its total futures OI rose.
- **B. Nifty PCR mood** (`pattern_words+pcr_mood`): a daily long swing turn is taken only if the Nifty's PCR (OI, all expiries) on the confirmation day is above its median over the last 250 sessions (at least 120).
- **C. OI gainer day** (`oi_gainers`):
  - **Signal:** on a day when an index member's near-month futures close rose 2% or more and its total futures OI rose 10% or more from the day before.
  - **Trade:** buy at the next open; stop at that day's low from the split-adjusted day candles; 2R target, 20 days, delivery costs (the D40 trade).
- **Judging, all three:** test years 2016..2026-04 and the D41 pass checks. The baseline for "better than" is every long swing turn | Open interest is the first information tested beyond price and volume. **Results: all three FAIL.** 85% of the long turns in the test years have futures data.
- **A, long build-up:** 4,670 trades, +0.047R, lower bound -0.017 at k=17, positive in 7/11 years, **better than every long turn in 9/11 years**, max drawdown 82.2R. The closest of any test so far, and the most consistent improvement over the baseline, but it fails two checks.
- **B, PCR mood:** 7,811 trades, +0.029R, lower bound -0.040 at k=18, 5/11 positive, better in 7/11.
- **C, OI gainer days:** 1,196 trades, -0.086R, win rate 38.4%, lower bound -0.188 at k=19, 4/11 positive, better in 4/11. In C the baseline row also contains the C trades, about 7% of it.
- **Nothing was changed after the results.** Ledger lines 17-19 | Owner decides: test A's filter is the only result consistently better than its baseline. Any variant of it is a new hypothesis |
| D47 | 2026-12-01 | **Owner: one holdout look for D46 test A (`pattern_words+oi_buildup`), although its research gate failed narrowly.** This is an exception to the charter's order (holdout only after a research pass), and it uses 1 of that strategy's 2 looks.
- **The rule is frozen exactly as in D46.**
- **Window:** 2026-05-01..2026-10-31, with data read only to 2026-10-31. A trade still open then closes at the last close.
- **Pass (PLAN 9.3 condition 4):** at least `min_holdout_trades` (30) trades and mean net R above 0.
- **Recorded:** in `ledger/holdout_looks.jsonl`.
- **Not settled by a pass:** a pass does not make test A tradable, because research still failed. It decides whether test A goes to forward paper | Test A is the only result that beat its baseline in 9 of 11 years. Six untouched months is the fastest honest check of whether that is real. Writing the exception down keeps it visible. **Result: FAIL** (look 1 of 2, `ledger/holdout_looks.jsonl`).
- **Test A:** 269 trades, mean net R -0.231, win rate 33.8% (research: 45.4%), avg win +1.10R, avg loss -0.91R, max drawdown 74.9R. Positive only in June 2026 (+0.140R); September 2026 was -0.747R with a 9% win rate.
- **Every long swing turn in the window:** 685 trades, -0.261R, win rate 32.6%. Test A was again slightly better than its baseline, but both lost heavily in a window that was bad for long swing turns.
- **Decision:** test A does not go to forward paper as a candidate. Nothing was changed after the result | The owner decides the next direction (T28 recording, or the charter decision of 2027-03-31) |
| D48 | 2026-12-01 | **Owner approves the T28 design with all 5 recommendations:**
- **Stocks:** the ~95 Nifty 100 members that trade in F&O.
- **Options:** NIFTY's two nearest expiries and BANKNIFTY's nearest, at +-20 strikes.
- **Depth:** every 10 seconds.
- **Starting:** by hand after login at first, then a Task Scheduler entry once it has run cleanly for a week.
- **Scope:** record only, with no paper strategy alongside.

Build `trademind record` | Order book, aggressor volume and intraday option OI have no history to buy or download, so they must be recorded from now on. Every market day not recorded is lost | After about 40 recorded days, the first test is specified with fixed rules, like every other |
| D49 | 2026-12-01 | **Expiry-day straddle tests, rules set before the run (owner: go ahead with expiry-day tests).**
- **Data:** NSE F&O bhavcopy daily option open, high, low and close, for NIFTY and BANKNIFTY on their own expiry days, 2016-01-01..2026-04-30 (`data fo-options`).
- **At-the-money strike:** the listed strike of that expiry nearest the index's open (A, B) or previous close (C), from Kite day candles of NIFTY 50 and NIFTY BANK.
- **The three tests:**
  - **A, long straddle:** buy the ATM call and put at the expiry day's open, sell both at its close.
  - **B, short straddle:** sell both at the open, buy both back at the close.
  - **C, overnight short straddle:** sell both at the previous session's close, buy back at the expiry close.
- **A day is skipped** if either leg has no trade (open or close 0).
- **Costs:** the configured OPT costs, with slippage of 0.5% of the premium on every fill. Brokerage of Rs 20 an order is spread over a fixed reference lot of 50 (NIFTY) or 25 (BANKNIFTY) units, because lot sizes changed over the years.
- **The unit:** net result as a share of the straddle premium at entry.
- **Pass, for each test and index:**
  - 100+ trades;
  - a bootstrap lower bound of the mean above 0, with Bonferroni over every ledger hypothesis;
  - positive in 2/3 of years with 10+ trades.
- **Also reported:** results before and after SEBI's index-derivative changes of 2024-11-20, and the worst day.
- **Ledger:** 6 hypotheses (3 tests x 2 indices).
- **Not tested:** stops and intraday timing. Daily data has no order of moves; T28 recordings will allow them | Expiry day is when option decay and gamma are largest, and the owner asked for an expiry-day strategy. Open-to-close and close-to-close straddles are the plainest tests the free data allows. **Results:** one of six passes (k=25, ledger lines 20-25). NIFTY BANK day candles were downloaded for the at-the-money reference.
- **Buying loses every year:** long straddles average -15.0% (NIFTY) and -17.8% (BANKNIFTY) of the premium, with a 30-31% win rate, positive in 1 of 10-11 years.
- **Short open-to-close, BANKNIFTY, PASS:** 465 trades, win rate 67.7%, mean +12.2% of premium (about +50 index points), lower bound +1.9%, positive in 8/10 years. It also lost in 2016, 2023 and 2026 to April (-21.6%). The worst day was -402% of premium (-886 points, 2016-09-29), and 7.5% of days lost more than the whole premium. Only 18 trades fall after 2024-11-20 (monthly expiries).
- **Short open-to-close, NIFTY:** +8.6% of premium, lower bound -2.0%, 9/11 years: fails narrowly.
- **Short overnight, both indices:** fail (+5.6% NIFTY, +8.9% BANKNIFTY; lower bounds below 0).
- **Nothing was changed after the results** | Owner decides the next step for the BANKNIFTY short straddle. Every short straddle has unlimited loss on a gap day |
| D50 | 2026-12-01 | **Owner: freeze a trap-avoiding entry rule and judge it on forward paper only** (`pattern_words+entry_filter`, v1).
- **Why:** a diagnosis of every daily long swing turn (2016..2026-04, 13,634 trades) found 29.9% were traps (stopped without ever reaching +0.5R, -1.09R each) and only 4.7% give-backs, so the entry is the main problem. Two facts known at entry warned of traps: a weak close on the confirmation day (37.1% traps, against 27.5% for a strong close) and a stop under 2% away (45.8%). They were found by looking at all those years, so the past is no longer a fair test.
- **The rule:** every daily long swing turn of D40 (a complete 4-letter word), taken only if:
  - the confirmation day closed in the top third of its range, `(close - low) / (high - low) >= 2/3`;
  - at the next open, the stop (the swing low) is more than 2% below the open.
- **Unchanged from D40:** next-open entry, 2R target, 20 sessions, delivery costs, Nifty 100 members on the confirmation day.
- **Forward paper:** from confirmations on 2026-12-02. `trademind patterns paper` runs each evening after the close, downloads the day's candles, lists tomorrow's entries and marks the open trades. Paper only.
- **Judging:** after 100 closed trades (about 6-8 weeks at about 2-3 a day). Pass if the mean net R is above 0 and the day-block bootstrap lower bound is above 0 at Bonferroni k; otherwise drop it. Nothing changes in between | The past years have been looked at, so only new days can test the rule honestly. Forward paper costs nothing but time. **Ledger line 26:** a dry run of the command from 2026-11-02 (November 2026: after the holdout window, not research data) recorded a hypothesis with that start date before the command was limited to the D50 start. It stays, and makes k one larger. That dry run showed 14 closed trades, 64% won, +0.84R mean: too few to judge, and not part of the D50 count | 100 closed trades |
| D51 | 2026-12-01 | **Owner: build the learning loop first, then test momentum.**
- **What was built:**
  - `docs/FINDINGS.md`, the research memory;
  - `services/learning/diagnose.py`, which reports why any trade set won or lost: costs, traps, give-backs, target reach, stability, decay and regime;
  - `trademind learn [--write]`, which diagnoses every saved test and proposes the next one by fixed rules.
- **Proposals are suggestions:** each runs only after owner approval, as a new ledger hypothesis.
- **First finding the loop produced itself:** daily long swing turns do better with the Nifty below its 200-day average (about +0.13R to +0.28R, against about 0R above). That is the opposite of D43's uptrend filter. It was seen on all research years, so it is a candidate for forward paper, not a result | The owner said the system was not learning. The lessons existed but lived only in the chat and in single decisions. Writing them down, and making every test produce a diagnosis, turns a list of failures into a record that guides the next test | The rules in `propose` change only with the owner's approval |
| D52 | 2026-12-01 | **Momentum portfolio test (T33), rules set before the run.** It follows NSE's Nifty200 Momentum 30 method on the data we have.
- **Universe:** the point-in-time Nifty 100 members with Kite day candles.
- **Rebalance:** at the close of the last session of June and of December, 2010-06..2025-12. The last period runs to 2026-04-30, the research end.
- **Score:**
  - 6-month (126-session) and 12-month (252-session) price returns, each divided by the annualised volatility of daily log returns over 252 sessions;
  - each ratio z-scored across that day's members, and the score is their mean;
  - a member needs 252 sessions of history.
- **Holdings:** the top 30 by score, equal weight, held to the next rebalance and left to drift. A stock whose data ends is held at its last close as cash.
- **Costs:** delivery costs (PLAN 7) on the traded value at each rebalance, on a Rs 10 lakh portfolio, plus 5 bps slippage a side.
- **Benchmark:** the same rules holding every member equally, with the same costs. The Nifty 50 price index is reported too.
- **Pass:**
  - the mean half-year excess return over the benchmark has a bootstrap lower bound above 0, with Bonferroni k from the ledger;
  - and momentum beats the benchmark in at least 2/3 of calendar years.
- **Ledger:** one hypothesis, `momentum_30` v1.
- **Known bias:** stocks Kite no longer serves (10-17% of member-days in 2010-2013) are missing from both portfolios | The best-evidenced strategy for Indian large caps in published research (NSE whitepaper; Maheshwari and Dhankar). It is a different style: two rebalances a year, aiming to beat the market rather than to win single trades. **Result: FAIL on the strict gate, but the best long-run result of any test** (ledger line 27, k=27).
- **CAGR, 2010-06..2026-04, prices only:** momentum 13.7%, equal-weight members 11.1%, Nifty 50 10.0%.
- **Max drawdown:** momentum -41.0%, equal weight -43.2%.
- **Costs:** turnover 83% a rebalance, about 0.15% of the portfolio each time.
- **Against equal weight:** mean half-year excess +1.39%, but the lower bound is -2.87%. It beat equal weight in 10 of 17 years (needs 12), lagging badly in 2015 (-16 points) and 2016 (-12).
- **Why it fails the gate:** 32 half-years cannot prove an edge of about 2-3 points a year. That is consistent with the literature: momentum pays on average over decades and goes through multi-year droughts.
- **Nothing was changed after the result** | Owner decides whether a long-run portfolio approach fits the project's aim | |
| D53 | 2026-12-01 | **Owner: close the learning loop (T34).** `trademind loop`, run each evening, does the following:
1. Diagnoses every daily long swing turn (2016+).
2. Turns the diagnosis into frozen paper variants by fixed rules (`learning/arena.py: generate`):
   - traps lead to an entry filter (strong close, stop more than 2% away);
   - a regime gap leads to a market filter on the better side;
   - moves too small for 2R lead to a 1.5R target or a 40-session hold on the entry rule;
   - costs above the gross edge lead to a 40-session hold;
   - the entry and market fixes are combined;
   - at most 6 new variants a round, plus the control (every turn).
3. Freezes each variant from the day after it is created, records it in the ledger, and never changes it.
4. Runs every variant side by side on new days only, as paper.
5. Scores each one against the control. At 100 closed trades a variant is **retired** unless its day-block lower bound is above 0 at Bonferroni k and its mean beats the control; then it goes to **owner review**.

It also prints each variant's result on the research years for orientation, marked as seen data, not evidence. Nothing reaches real money without the owner | The owner wants a system that learns by itself. Learning from the past again is fishing, because the research years are used up. So the loop learns from new days, in parallel, with fixed rules for adding, retiring and promoting | Owner review of any variant that passes |

## Findings worth knowing

- **Real data, research year 2025-05..2026-04 (D33).** Costs were not what failed: they came in at the low end of the charter's estimate (0.15R to 0.19R). The strategies had no gross edge to begin with. Pockets that look good (for example `orb_momentum` in `LOW_VOLATILITY`, +0.34R gross on 27 trades) are too small to judge, and picking them after the fact would be tuning.
- **Kite day candles agree with 1-minute data** (checked 2026-11-30, 2024-11..2026-11, 11 symbols). Open, high and low match within a tick on over 99% of complete days. Daily volume is never below the 1-minute sum, but usually 0.5% to 3% above it, because the pre-open and closing sessions aren't in minute candles. NSE's official close differs from the last minute's close on most days. Ten of the stocks lack 14 one-off special sessions (Muhurat and Saturday sessions) that NIFTY 50 has.
- **Stock 1-minute candles end at 15:14 from 2026-08-03.** Kite's stock candles have no 15:15-15:29 bars on all 80 sessions checked since then; index candles still run to 15:29. Cause confirmed 2026-12-01: NSE's Closing Auction Session for F&O stocks (15:15-15:35), which SEBI moves to 15:30-15:40 from 2026-12-07, when stock trading runs to 15:30 again. Handling: D37.

- **Costs dominate short holds.** One Nifty futures round trip costs about Rs 1,067 (about 14 points). `first_half_hour_momentum`, which holds about 20 minutes, loses about 37% of its gross moves to costs on synthetic data.
- **`intraday_contraction` almost never triggers on random-walk data.** The tight-then-breakout sequence is rare without real market structure. The rules are proven by unit tests; real data will show how often it fires. Parameters were not loosened.
