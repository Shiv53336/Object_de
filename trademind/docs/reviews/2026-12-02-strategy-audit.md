# TRADEMIND Strategy Audit: What to Keep, Change, Remove and Add (NSE, December 2026)

> **Status:** research input for the owner, written 2026-12-02 from published papers, SEBI/NSE documents and practitioner sources. It is **not** an approved decision. Nothing here changes a strategy, the ledger or `DECISIONS.md`; any change goes through an owner-approved spec with its rules fixed before the run (`CLAUDE.md`, "Do not tune"). Strategy results quoted below come from `docs/FINDINGS.md` as of 2026-12-01. T36 (Varsity option buying and debit spreads, committed 2026-12-02 18:04) was added after this review was written and is not covered by it.

Remove all six intraday chart strategies and the 1-minute event detectors. Shrink the book to four evidence-backed families: (1) a rebuilt cross-sectional momentum portfolio on a broader universe than the Nifty 100, (2) daily short-term reversal ("swing turns") traded only when volatility is high, (3) defined-risk weekly NIFTY premium selling, and (4) a slow time-series trend overlay on the index. Then add PEAD as the main new research line. Both the literature and the ledger point the same way. Patterns that need intraday precision or chart reading lose money before costs in India. The edges that survive are slow, risk-premium-like effects (momentum, the variance risk premium, liquidity-provision reversal), and they need big samples, careful sizing and honest statistics to measure.

## TL;DR

- **Remove:** orb_momentum, failed_orb_fade, overextension_fade, intraday_contraction, first_half_hour_momentum (stock version), sweep_reversal, the 1-minute event detectors and the ridge filter as a trading engine, accum_dist_breakout, swing_vcp v1/v2, candlestick "pattern words", pairs trading, long straddles and the OI/PCR signals. None of them has after-cost, data-snooping-robust evidence. Our own results already show a negative gross edge or failed holdouts.
- **Change:** rebuild the Momentum 30 portfolio. Use a broader universe (Nifty 200/500, point-in-time), add volatility scaling and a 52-week-high signal, and benchmark it against the investable Nifty200 Momentum 30 index fund. Recast "daily long swing turns" as a regime-conditional short-term-reversal strategy. Move expiry-day straddles to NIFTY weekly, using defined-risk or strangle structures, with re-estimation only on data after November 2024. BANKNIFTY weekly expiries no longer exist, and SEBI's FY26 study shows 59% of index-option turnover is 0DTE.
- **Methodology:** the 100-trade forward judgement cannot statistically confirm an edge of a few hundredths of R. Use it only as a kill switch. Count every variant as a trial, report Deflated Sharpe and PBO, and use a block-bootstrap SPA/StepM test. Keep the Bonferroni hurdle (≈ t ≥ 3 at k = 32), which matches Harvey, Liu and Zhu's recommended hurdle.

## Key findings

1. **Our intraday results match the literature.** Three facts work against intraday rules on NSE stocks:
   - **Costs.** A 0.09–0.16R round trip has to be beaten by a gross edge that the literature rarely shows above a few basis points per trade.
   - **Negative intraday drift.** Nifty's long-run return has come almost entirely overnight. Practitioner decompositions (Calm Investor; LinkedIn and Substack studies) find intraday returns flat to negative over 2000–2026. Any long-biased intraday rule starts from a headwind.
   - **Data snooping.** Classic tests of large technical-rule universes find that apparent profitability disappears once you correct for the search: Sullivan, Timmermann and White (1999) with White's Reality Check, and Bajgrowicz and Scaillet (2012) with false-discovery-rate control and costs.
2. **Market-level intraday momentum exists but is too small for retail costs.** Gao, Han, Li and Zhou (2018, JFE 129(2)) document it in S&P 500 ETF (SPY) data from 1993–2013. Li et al. (FoFI 2020) extend it to 16 international markets (pooled slope 2.86, t = 7.53). Adarsh Motwani's working paper "Hedging Demand and Intraday Momentum within the Indian Stock Market" (EADA Business School, 2024) reports about 2.96% a year on Nifty futures before frictions. A vendor backtest on NIFTY futures (Quantsapp, Oct 2025–Sep 2026, 233 trades) made a combined ≈ ₹44,000 before costs. That is about ₹190 per trade per lot, against our ≈ ₹1,067 round-trip cost. Net, it loses heavily.
3. **The best-documented ORB result needs a universe we don't have.** Zarattini, Barbon and Aziz (SSRN 4729284) report a Sharpe of about 2.8 for a 5-minute ORB. They got it only on "Stocks in Play" (relative opening volume ≥ 100%) chosen from 7,000+ US stocks over 2016–2023. Ten fixed NSE stocks cannot reproduce the selection effect that drives that result.
4. **Candlestick patterns have no robust value after data-snooping controls.** Studies include Marshall, Young and Rose (2006) on DJIA stocks; Duvinage, Mazza and Petitjean (2013) on 5-minute data; and Tharavanij et al. (2017) on Thailand. A minority of results appear only with particular exit rules (Caginalp–Laurent). That is a classic forking-paths signature.
5. **Momentum is real in India, but weak in large caps.** Chui, Ranganathan, Rohit and Veeraraghavan (Pacific-Basin Finance Journal vol. 82, Dec 2023) find significant intermediate- and long-term price momentum in BSE-listed stocks, strongest in the most liquid portfolio, with short- and intermediate-term reversals only among the most illiquid portfolios. Mandhyan (SSRN, 431 stocks, 2015–2023) finds:
   - Big-cap winner-minus-loser spreads are statistically insignificant.
   - Mid-cap 52-week-high momentum earns 0.987% a month.
   - The full-universe combined signal earns 0.905% a month (t = 2.30).

   This largely explains why our Nifty-100-only Momentum 30 beat equal weight in just 10 of 17 years.
6. **The NIFTY variance risk premium is real but smaller than it looks, and mostly tail compensation.** Angarkhe (SSRN 7733420, Nov 2026, not peer-reviewed) finds:
   - India VIX exceeded subsequent 30-day realised volatility by 3.26 vol points on average over 2008–2026, on 82% of days.
   - Weekly ATM IV exceeded realised volatility to expiry by only 2.22 points over 2020–2026.
   - Only a **short strangle** cleared zero after multiple-testing correction; the short straddle did not.
   - Five weeks erased 64% of a short straddle's cumulative gain.
7. **Regulation changed the option dataset.** SEBI's 1 October 2024 circular:
   - limited weekly expiries to one benchmark index per exchange from 20 November 2024, so BANKNIFTY weeklies were discontinued;
   - raised minimum contract value to ₹15 lakh (Nifty lot from 25 to 75);
   - added a 2% extreme-loss margin on short options on expiry day;
   - removed the calendar-spread margin offset on expiry day from 1 February 2025.

   Our BANKNIFTY open-to-close short-straddle history (+12.2% of premium, 8/10 years) mostly describes a contract cycle that no longer exists.
8. **Retail F&O outcomes are dismal, but sellers differ.** SEBI's studies show:
   - 93% of individual F&O traders lost money over FY22–FY24 (losses above ₹1.8 lakh crore).
   - Nearly 91% lost in FY25 per SEBI's July 2025 study (top 13 brokers, ≈ 96 lakh traders), with net losses up 41% from ₹74,812 crore in FY24 to ₹1,05,603 crore; SEBI's August 2026 study reportedly revises FY25 losses to ₹1.12 lakh crore.
   - FY26 (press release 20 August 2026): 87.7% lost, aggregate losses ≈ ₹91,685 crore, about 92% of losses from options.

   About 97% of traders were mainly option buyers. The ≈ 2% who were mainly sellers were the only group with a positive median return on capital. Proprietary traders made ≈ ₹44,000 crore gross, and 99% of FPI and prop profits went to entities that used algorithmic orders. The structural side of the trade that pays is premium selling with professional risk control, not directional option buying.

## (a) Verdict table: every strategy currently in the code

| Strategy | Verdict | Specific change / reasoning | Key evidence |
|---|---|---|---|
| orb_momentum (5/15-min) | **REMOVE** | Gross edge is negative on our data. The only strong ORB evidence depends on choosing "stocks in play" from thousands of names. If ever revisited, the only defensible version is a 5-minute ORB on the full F&O stock list, filtered by relative opening volume ≥ 100% on news days. That needs data we don't have. | Zarattini, Barbon & Aziz (SSRN 4729284); our gross −0.04 to −0.15R |
| failed_orb_fade | **REMOVE** | No peer-reviewed support. It is the mirror image of a losing rule, and fading a losing rule doesn't create an edge once you pay costs twice. | Sullivan, Timmermann & White (1999); Bajgrowicz & Scaillet (2012) |
| overextension_fade (VWAP reversion) | **REMOVE** | Intraday reversion edges are tiny next to 0.09–0.16R costs. Published VWAP work by the ORB authors is trend-following, not fading. | Our results; intraday cost arithmetic |
| intraday_contraction (intraday VCP) | **REMOVE** | Not a documented effect. It combines two weak ideas (VCP plus intraday breakout) and adds trials to the ledger. | No academic support found |
| first_half_hour_momentum | **REMOVE (stock version); ARCHIVE (NIFTY futures version)** | The effect is a market-level phenomenon (Gao et al. 2018). Gross per-trade edge on NIFTY futures is ≈ ₹190 per lot against a ≈ ₹1,067 round trip. Keep a NIFTY-only monitor, untraded, in case costs fall. NSE's closing-session changes will alter last-half-hour microstructure. | Gao et al. (2018, JFE); Li et al. (FoFI 2020); Quantsapp NIFTY backtest |
| sweep_reversal (stop-run fade) | **REMOVE** | "Liquidity sweep" is a practitioner narrative with no out-of-sample academic test. The intraday family is a confirmed dead end. | — |
| 1-min event detectors + ridge filter | **REMOVE as a trading engine; KEEP the infrastructure** | A meta-filter can rank events but can't turn a negative-gross population positive: the top 5% are still −0.04 to −0.09R. Keep the walk-forward ridge code for daily cross-sectional models. | Our results |
| swing_vcp v1 | **REMOVE (replace)** | No peer-reviewed evidence for VCP. The academically documented cousin is 52-week-high proximity (George & Hwang 2004), which is strong in Indian mid-caps. Put a 52WH-proximity score into the momentum portfolio instead. | George & Hwang (2004, JF); Mandhyan (SSRN) |
| swing_vcp_v2 (looser + Supertrend exit) | **REMOVE** | Loosening thresholds after v1 disappointed is a post-hoc variant. It should count as an additional trial, not a new idea. | Harvey, Liu & Zhu (2016) logic |
| accum_dist_breakout (Dow/CMF/A-D + Supertrend) | **REMOVE** | Several weak indicators stacked together, with no published after-cost evidence for CMF or the A/D line. Volume does carry information inside momentum (Chui et al. 2023 find Indian momentum is more significant in the most liquid portfolio), so test turnover only as a momentum-conditioning variable. | Chui et al. (Pacific-Basin Finance Journal, 2023) |
| supertrend_trend (dual EMA + Supertrend) | **CHANGE** | Replace it with plain time-series momentum (12-month sign and/or 10-month or 200-day moving average) on NIFTY futures or a Nifty ETF, with volatility scaling, as a portfolio-level overlay. This keeps the useful part (trend) and drops the over-parameterised part. | Moskowitz, Ooi & Pedersen (2012); our 200-DMA regime finding |
| daily long swing turns (candles + S/R + confluence) | **CHANGE** | Strip out candlestick words and S/R confluence voting. Recast it as a cross-sectional short-term reversal: buy the Nifty 100/200 stocks with the worst 1–5-day returns relative to their sector. Trade **only** when Nifty is below its 200-DMA or India VIX is above a pre-set percentile. Replace the 20-day time stop with a 5–10-day stop matched to the reversal horizon. Our +0.13 to +0.28R below the 200-DMA matches the liquidity-provision explanation of reversal. ≈ 0R above it plus 2024–26 decay means it is not a standalone edge. | Chui et al. (Pacific-Basin Finance Journal 2023: reversals found among the most illiquid Indian stocks); Marshall, Young & Rose (2006) on candlesticks |
| statistical pairs trading (Varsity Module 10) | **REMOVE** | Indian replications are poor once you add costs and walk-forward: a QuantInsti EPAT study, 2016–2025, found 0.30% annual return, Sharpe 0.089 and −34% max drawdown. The intraday version went from +1.3% gross to −3.7% net. Shorting via single-stock futures adds lot-size, basis and rollover friction. Gatev et al.'s US profits declined over time. | QuantInsti EPAT project; Gatev, Goetzmann & Rouwenhorst (2006) |
| momentum portfolio (Nifty200 Mom 30 method on Nifty 100) | **KEEP and CHANGE (top priority)** | (i) Universe: point-in-time Nifty 200 → Nifty 500. Momentum lives in mid-caps, not the Nifty 100. (ii) Add a 52WH-proximity component and test residual momentum as **one** pre-registered alternative. (iii) Scale exposure by trailing 6-month momentum-portfolio volatility to blunt crashes. (iv) Keep semi-annual rebalancing: NSE's 2026 whitepaper finds the quarterly Nifty200 Momentum 30 beat semi-annual in only 6 of 20 years. (v) Benchmark against the Nifty200 Momentum 30 TRI. If we can't beat an index fund we can buy, buy the fund. | NSE Indices momentum whitepaper (2026); Mandhyan (SSRN); Daniel & Moskowitz (2016); Barroso & Santa-Clara (2015) |
| expiry-day straddles — long | **REMOVE** | −15% to −18% of premium is exactly what a positive VRP predicts. Long volatility is the side that pays the premium. | Angarkhe (2026); Indian VRP literature |
| expiry-day straddles — short | **CHANGE** | Re-estimate on NIFTY weekly 0DTE using **only post-20-Nov-2024** data, with today's lot size, the 2% expiry-day ELM and current STT. Test a short strangle and an iron condor against the naked straddle as pre-registered alternatives. Cap risk per trade. Treat the BANKNIFTY result as history: only monthly BANKNIFTY expiries remain. | SEBI circular SEBI/HO/MRD/TPD-1/P/CIR/2024/132; Angarkhe (2026) |
| F&O OI signals (long build-up, PCR mood) | **REMOVE** | Failed holdout. This review found no robust out-of-sample Indian evidence. Retesting variants would only burn hypothesis budget. | Our holdout (D47) |

## (b) What the evidence says, family by family

**Opening range breakout.** The strongest modern evidence is the Zarattini–Barbon–Aziz 5-minute ORB on US stocks over 2016–2023: Sharpe ≈ 2.81 and more than 1,600% cumulative. It works only on high relative-volume "stocks in play". Independent retail replications that add the costs the paper left out report failure. No peer-reviewed NSE replication was found. Verdict: not viable on 10 fixed stocks at our costs.

**Intraday momentum (first half-hour predicts last half-hour).** Gao et al. (2018) find the first half-hour return predicts the last half-hour return with an R² of 1.6% for SPY over 1993–2013, stronger on high-volatility and high-volume days. The international replication covers 16 markets. Motwani's (2024) Nifty-futures working paper attributes the effect to hedging demand. The edge is a few index points per day, so one Nifty futures round trip (≈ 14 points) absorbs it. Stocks are worse: wider spreads, higher costs and more idiosyncratic noise.

**VWAP mean reversion, stop-run reversal, failed-breakout fades.** No credible peer-reviewed or out-of-sample-tested evidence turned up. These are practitioner constructs. Given SEBI's finding that 71% of intraday cash traders lost money in FY23 (July 2024 study), the prior on these setups should be negative.

**VCP / Minervini breakouts.** No academic studies. The related documented effect is 52-week-high momentum. In India it is strong in mid-caps (0.987% a month WML) and insignificant in big caps (Mandhyan, 2015–2023). Earlier Indian work also reports 52-week-high effects (Sharma & Mehra 2014, cited in subsequent literature). Fold the idea into ranking rather than pattern detection.

**Chaikin Money Flow / A-D line.** No robust out-of-sample evidence. Volume and turnover do condition momentum in India, so volume matters as a *conditioning* variable, not as a standalone oscillator.

**Supertrend / EMA crossovers.** These are re-parameterisations of trend-following. Large rule-universe tests find single-stock technical rules don't beat buy-and-hold after search correction (Sullivan, Timmermann & White 1999; Bajgrowicz & Scaillet 2012). Park and Irwin's (2007) survey found positive results in many "modern" studies but flagged data snooping, ex-post rule selection and cost problems. The defensible form is diversified, slow time-series momentum at index or asset level, not per-stock Supertrend flips.

**Candlestick patterns and support/resistance.** Negative after bootstrap and snooping controls (Marshall, Young & Rose 2006). Intraday candlestick rules don't beat buy-and-hold after costs and snooping correction (Duvinage et al. 2013). Thai SET50 patterns are mostly not different from zero (Tharavanij et al. 2017). Remove them as signals.

**Pairs trading / cointegration.** Gatev, Goetzmann and Rouwenhorst (2006) showed US profits that declined over time. Indian evidence is mostly in-sample sector studies without proper costs (e.g., Sen 2022 on arXiv). Cost-aware Indian replications are weak (QuantInsti EPAT: Sharpe 0.089). Indian cash markets don't allow overnight shorting, so the short leg needs single-stock futures. Not worth the complexity.

**Cross-sectional momentum in India.** Real but crash-prone:
- StockViz notes naïve monthly-rebalanced Indian momentum has suffered 50%+ drawdowns every 3–4 years, consistent with our −41%.
- Volatility scaling reduces momentum crashes across 48 countries, per the enhanced-momentum literature on India.
- Combining relative and absolute (time-series) strength beats plain momentum in India.
- Nigam and Pandey (Algorithmic Finance, 2023) find a lagged 6-month signal with quarterly rebalancing gives the best risk-adjusted long-only result in Indian equities. This conflicts with NSE's finding that semi-annual rebalancing usually beats quarterly. Choose one pre-registered schedule.
- McLean and Pontiff (2016, Journal of Finance, 97 predictors) find portfolio returns are 26% lower out-of-sample and 58% lower post-publication. Expect a smaller edge than the backtest.

**Short-term reversal and mean reversion.** Documented in India by Chui et al. (Pacific-Basin Finance Journal 2023), but only among the most illiquid portfolios, which is a caution for a Nifty 100/200 universe. Theory and US evidence (Nagel 2012) link reversal profits to liquidity provision, which pays most when volatility is high. That matches our regime split exactly. This is the best-founded reading of our only positive daily result.

**Options selling / VRP.**
- India VIX overstates subsequent realised volatility on 82% of days.
- Measured properly, overnight moves carry 42–46% of realised variance. Weekly ATM premium is about 2.22 vol points, half the naive figure.
- Only short strangles survive multiple testing (Angarkhe 2026). This is consistent with the "priced in the wings" finding: OTM options are relatively more overpriced.
- A Nifty options study (2017–2020) found delta-hedged short positions earned their premium **overnight**, with insignificant intraday returns. That conflicts with our positive open-to-close BANKNIFTY result. The author's companion paper puts the overnight share at 0.16 under one method and 0.56 under another, so the point is genuinely unresolved.

**SEBI 2024–25 changes.**
- Weekly expiries were cut to NIFTY (NSE) and SENSEX (BSE) from 20 November 2024.
- Lot sizes roughly tripled (Nifty 25→75; BANKNIFTY 15→30).
- An extra 2% ELM applies to short options on expiry day.
- The calendar-spread offset on expiry day was removed from 1 February 2025.
- A later SEBI circular (26 May 2025) restricted expiry days to Tuesday or Thursday.

Any backtest using pre-November-2024 BANKNIFTY weeklies is evidence about a market that no longer exists.

**OI and PCR signals.** Our test failed holdout, and this review found no robust after-cost Indian evidence. Remove.

**Regime filters.** Two separate uses:
- **Exposure filter (useful).** A 200-DMA or 10-month MA on the index lowers drawdowns for trend and long-only exposure. Our below-200-DMA result shows it can also *condition* reversal strategies, in the opposite direction.
- **Volatility management (mixed).** Moreira and Muir (2017) report alphas from scaling by inverse variance. Cederburg et al. (2020) find the gains mostly fail out-of-sample across 103 portfolios, and Barroso and Detzel (2021) find they don't survive costs. DeMiguel et al. (JF 2024) rescue a *multifactor* version net of costs. Vol-scale momentum, where crash evidence is strongest, but don't expect alpha from vol-timing everything.

## (c) Ranked list of strategies to ADD

| Rank | Strategy | Evidence strength | India relevance | Holding period | Cost sensitivity | Data needed | Capacity |
|---|---|---|---|---|---|---|---|
| 1 | **Broad-universe momentum with 52WH proximity, vol-scaled** (rebuild of our momentum) | Strong globally; moderate–strong in India mid-caps | Mandhyan: mid-cap 52WH WML 0.987%/mo; NSE indices live since 2005 | 6 months (semi-annual rebalance with rank buffer) | Low (≈ 2 rebalances a year) | Point-in-time Nifty 200/500 constituents + Kite daily candles | High for retail |
| 2 | **Regime-conditional short-term reversal** (rebuild of swing turns) | Moderate (global; India evidence from Chui et al. 2023 is limited to illiquid stocks) | Our own +0.13 to +0.28R below the 200-DMA | 3–10 days | Medium (≈ 0.06R per trade at our swing costs) | Daily candles, India VIX, sector mapping | Medium |
| 3 | **Weekly NIFTY short strangle / iron condor**, flat over weekends and holidays | Moderate; real VRP but tail-driven | Angarkhe (2026): only strangles survive multiple testing; flat-over-weekend keeps 96.6% of premium and cuts 49.1% of tail (companion paper, not peer-reviewed) | 1–5 days | Medium–high (4 legs; STT on exercise) | Intraday option prices (we have daily only, so get minute option data) | Medium; margin-intensive |
| 4 | **PEAD** (earnings-announcement return or SUE drift) | Strong globally; repeatedly documented in India | Harshita, Singh & Yadav (2018): significant drift over 64 days, ≈ 6% top-vs-bottom over 2002–2017; robust to beta, size, P/B, illiquidity and idiosyncratic volatility | 20–60 days | Low–medium | Earnings dates from NSE corporate announcements; price-based surprise from daily candles (Kite has no fundamentals) | Medium |
| 5 | **Time-series trend on NIFTY** (12-month sign / 10-month MA, vol-targeted) | Strong globally (Moskowitz, Ooi & Pedersen 2012); thinner India-specific evidence | Our 200-DMA regime effect | Months | Low (few switches; ≈ 14 points per futures round trip plus rolls) | Daily Nifty, futures roll data | High |
| 6 | **Low-volatility / quality tilt** | Mixed in India | Tulsyan, Joshipura & Mishra (QREF 2025): flat risk-return relation in the Nifty 500, 2003–2022. Pandey & Samanta found no anomaly in 2001–2014. Low-vol indices recently fell more than the market (Value Research) | 6–12 months | Low | Daily candles (vol); fundamentals for quality | High |
| 7 | **Overnight-drift awareness** (hold overnight, avoid intraday longs) | Robust descriptive pattern; tradability doubtful | Nifty overnight vs intraday decompositions; Kamath (SSRN 2026) tests Nifty-futures overnight-only exposure against frictions | 1 night | Very high: daily round trips ≈ the edge | 1-min/daily Nifty futures | — |
| 8 | **Turn-of-the-month on NIFTY futures** | Mixed (2005–10 none; 1993–2013 and 2007–2023 significant, stronger in small caps, linked to DII flows) | Review of Finance and Banking (2023) | ≈ 4 days a month | Medium (one round trip a month) | Daily Nifty | High |
| 9 | **Nifty 50 index inclusion/exclusion** | Weak and decaying | Chhatwani: +1.8% CAR over 10 days post-inclusion, reversed within ≈ 60 days; other studies find no exploitable excess | Days–weeks | Medium | NSE index-change announcements | Low (≈ 2 reviews a year, few names) |

**Not recommended for now:**
- FII/DII flow signals, delivery-percentage signals, pre-holiday effects and sector rotation. This review found no rigorous after-cost Indian evidence, and each costs at least one hypothesis slot.
- Dual momentum, which is just ranks 1 + 5 combined.
- Covered calls and put-writing indices. NSE runs **no** Nifty BuyWrite or PutWrite index; its strategy-index list has none. The only evidence is US (Cboe BXM/PUT). Treat rank 3 as our put-writing research line.

## (d) Risk-management recommendations

1. **Portfolio vol targeting at the sleeve level.**
   - Target 10–12% annualised volatility for the momentum sleeve, scaled by trailing 6-month realised volatility of the sleeve itself. This is the Barroso & Santa-Clara and Daniel & Moskowitz fix for momentum crashes, which hit after bear markets as volatility rebounds.
   - Don't vol-time every sleeve by default (Cederburg et al. 2020).
2. **Fractional Kelly, capped.**
   - Size at ≤ ¼ Kelly computed from the *deflated* or haircut edge, not the backtest edge.
   - For an edge like the swing turns (+0.012R), Kelly is ≈ 0. A regime-on version at +0.13R justifies only small risk per trade, e.g. 0.25–0.5% of equity.
3. **Short options: size to the tail, not the average.**
   - The worst BANKNIFTY day was −402% of premium. Size so that a loss of **2× the historical worst** costs ≤ 2–3% of equity.
   - Prefer strangles over straddles (Angarkhe: only strangles survive multiple testing).
   - Be flat over weekends and holidays (companion paper: keeps 96.6% of premium, removes 49.1% of tail).
   - On wings: the same author finds 5% wings keep 51.7% of strangle premium but cut only 8.3% of 5% CVaR, costing ≈ 6.47 index points a week relative to simply downsizing. On that evidence, downsizing is cheaper tail control than buying wings.
   - **For any live deployment, still use defined risk (iron condor).** A naked short leaves the account open to unlimited gap losses and margin calls, and the 2% expiry-day ELM raises margin anyway. In paper trading, run both and compare.
4. **Drawdown control.**
   - Use a hard sleeve-level drawdown stop (e.g., halve risk at −15%, stop at −25% pending review).
   - Use a correlation-aware cap: short strangles, long momentum and reversal longs all lose in the same crash.
5. **Capital allocation.** Weight sleeves by risk (equal risk contribution), not by backtest Sharpe. Backtest Sharpe ranks are the least reliable statistic we have.

## (e) Methodology recommendations

1. **Keep Bonferroni (k = 32 → α ≈ 0.0016, z ≈ 2.95).** It matches Harvey, Liu and Zhu's t ≈ 3 hurdle.
   - Count **every** variant as a trial: v1/v2, threshold sweeps and exit-rule swaps. VCP v2 and the CL-vs-MYR exits are exactly how candlestick studies fooled themselves.
   - Bonferroni is conservative for correlated strategies, so add a block-bootstrap Hansen SPA or Romano–Wolf StepM test on each family.
2. **Report the Deflated Sharpe Ratio** (Bailey & López de Prado 2014), using the true trial count and the skew and kurtosis of returns. This matters especially for short options. Report the **probability of backtest overfitting** via combinatorially symmetric cross-validation (Bailey et al. 2017) for any parameterised rule.
3. **Fix the 100-trade forward test.** With per-trade standard deviation ≈ 1.2R, 100 trades give a standard error of ≈ 0.12R. That can't distinguish +0.05R from zero or even from −0.15R. Detecting μ = 0.05R at t = 3 needs about (3 × 1.2 / 0.05)² ≈ 5,200 trades. So:
   - use the forward test as a **kill switch** (e.g., a sequential probability ratio test against a pre-set negative edge);
   - judge edges on pooled walk-forward plus holdout evidence;
   - shift effort toward strategies where each "trade" is a portfolio rebalance across many names.
4. **Portfolio strategies need years, not trades.** An excess return of 2.6% a year over equal weight with ≈ 10% tracking error is an information ratio ≈ 0.26. Reaching t = 2 takes about (2 / 0.26)² ≈ 59 years. The bootstrap gate is unreachable for this kind of strategy. Replace it with:
   - (i) consistency with the out-of-sample literature;
   - (ii) a DSR > 0.95 at the real trial count;
   - (iii) beating the investable index fund after costs.
5. **Regime-break discipline.** Treat 20 November 2024 (index derivatives) and any later market-structure change (e.g., NSE closing-session changes) as hard sample boundaries. Don't pool across them without a structural-break test.
6. **Expect decay.** Haircut every backtested edge by at least the McLean–Pontiff post-publication decay (58% lower post-publication across 97 predictors) before sizing.

## Prioritised action plan

1. **This week: delete or archive.** Freeze and archive all intraday strategies, event detectors, accum_dist_breakout, swing_vcp v1/v2, pairs, long straddles and OI/PCR. Log the removals in the hypotheses ledger so the trial count stays honest.
2. **Weeks 1–4: momentum rebuild (highest expected value).**
   - Build point-in-time Nifty 200/500 membership.
   - Pre-register one primary spec: NSE-style 6/12-month vol-adjusted score + 52WH proximity, semi-annual, with rank buffer and sleeve vol targeting.
   - Pre-register one alternative: residual momentum.
   - Benchmark against Nifty200 Momentum 30 TRI and equal weight after costs.
3. **Weeks 2–6: regime-conditional reversal.** Rewrite swing turns as a cross-sectional 1–5-day loser basket, active only below the 200-DMA or above a high India VIX percentile, with a 5–10-day exit. Validate on the May–Oct 2026 holdout once, then paper-trade.
4. **Weeks 4–10: NIFTY weekly VRP.**
   - Get minute-level NIFTY option data from November 2024 onward.
   - Pre-register: short strangle versus iron condor, flat over weekends and holidays, tail-based sizing.
   - Judge on DSR and tail metrics (CVaR, worst week), not win rate.
5. **Months 2–3: PEAD.** Scrape NSE results dates. Define the surprise as the 3-day earnings-announcement abnormal return. Hold 20–60 days, long-only (with an optional futures short leg on liquid F&O names).
6. **Month 3: trend overlay.** Use 12-month or 10-month-MA TSMOM on NIFTY as a risk switch for the long-only sleeves. Then test turn-of-the-month as one cheap pre-registered hypothesis.
7. **Ongoing:**
   - Upgrade the stats stack: DSR, PBO and SPA/StepM.
   - Convert the 100-trade review into a sequential kill switch.
   - Cap the active book at roughly 4–6 live sleeves so each gets enough capital and attention to be measured.

## Caveats

- Several Indian sources here are working papers, low-tier journals, theses or practitioner blogs: the Angarkhe papers (not peer-reviewed), Mandhyan (SSRN), the Quantsapp backtest, QuantInsti EPAT, GitHub replications, and the overnight-return blogs. They are directional evidence, not settled fact. Where they conflict (low volatility in India; turn-of-month; overnight versus intraday share of the VRP), the conflict is noted rather than resolved.
- Much core evidence is from developed markets only: Gao et al. ORB/intraday momentum, Moskowitz–Ooi–Pedersen trend, Moreira–Muir/Cederburg vol management, Gatev pairs, McLean–Pontiff decay and the Harvey–Liu–Zhu hurdles.
- The trade-count and years-to-significance figures are illustrative calculations using assumed volatilities (≈ 1.2R per trade; ≈ 10% tracking error). Recompute them with our own dispersion.
- Secondary sources give different SEBI trader counts (e.g., FY26 active individuals of 78.6 lakh versus 87.5 lakh). The figures above follow SEBI's 20 August 2026 press release where possible.
- This is a research and paper-trading assessment, not investment advice. Short-option strategies can lose many multiples of premium in a single session.

## Sources

- https://www.nber.org/system/files/working_papers/w20592/w20592.pdf
- https://thecalminvestor.com/the-night-shift-how-market-returns-happen-while-you-sleep/
- https://www.st-andrews.ac.uk/~wwwecon/repecfiles/2/1302.pdf
- https://www.quantsapp.com/backtesting/strategies/last-half-hour-intraday-momentum
- https://www.wealth-lab.com/api/discussion/download/pdf/8007-ssrn-4729284-1-pdf
- https://concretumgroup.com/a-profitable-day-trading-strategy-for-the-u-s-equity-market/
- https://stick-stocks.com/blog/en/do-candlestick-patterns-work
- https://econpapers.repec.org/paper/sinwpaper/14-a010.htm
- https://papers.ssrn.com/sol3/papers.cfm?abstract_id=6951339
- https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7733420
- https://www.mstock.com/articles/new-f-and-o-margin-norms
- https://gale.in/sebi-fo-rules-explained/
- https://righttoinformation.wiki/sebi-fno-rules-2024-lot-size-weekly-expiry-india
- https://static.ixambee.com/public/miscellaneous-pdf/sebi_circulars_summary_october_20241730802212.pdf
- https://www.sebi.gov.in/sebi_data/attachdocs/oct-2024/1727786261636.pdf
- https://www.tradicted.com/research/sebi-fo-traders-2024/
- https://alphafunda.com/sebi-fno-study-retail-traders-losses/
- https://www.sebi.gov.in/sebi_data/attachdocs/aug-2026/1787236407005.pdf
- https://accelpix.com/blog/best-time-for-intraday-trading-india/
- https://ideas.repec.org/a/hur/ijaraf/v3y2013i1p149-157.html
- https://blog.quantinsti.com/cointegrated-pairs-trading-indian-equity-market-epat-project/
- https://github.com/avadhi3103/Intraday-Pairs-Trading
- https://github.com/vighnesh7200/pairs-trading-nse
- https://www.niftyindices.com/docs/default-source/indices/nifty500-momentum-50/momentum-strategy-whitepaper_2026.pdf
- https://www.sciencedirect.com/science/article/abs/pii/S1059056020301222
- https://github.com/OMV0601/ORB
- http://wp.lancs.ac.uk/fofi2020/files/2020/04/FoFI-2020-092-Zeming-Li.pdf
- https://www.researchgate.net/publication/273517801_How_smart_is_the_strategy_of_investing_in_52-week_high_hitting_stocks_with_past_positive_net_profit_in_Indian_market
- https://www.sciencedirect.com/science/article/abs/pii/S0927538X23002640
- https://www.researchgate.net/publication/227624036_How_rewarding_is_technical_analysis_in_the_Indian_stock_market
- https://scispace.com/pdf/candlestick-technical-trading-strategies-can-they-create-2whgphf6vm.pdf
- https://arxiv.org/pdf/2211.07080
- https://stockviz.substack.com/p/momentum-without-the-crash
- https://www.researchgate.net/publication/382879990_Relative_absolute_or_combined_strength_momentum_strategies_what_works_for_India
- https://journals.sagepub.com/doi/10.3233/AF-220399
- https://globalresearchspace.com/space?star=W7240230245
- https://www.bohrium.com/paper-details/the-asymmetry-in-day-and-night-option-returns-evidence-from-an-emerging-market/995867968694910977-11192
- https://sasonline.in/bulletin.php?p=850
- https://www.researchgate.net/publication/341087390_On_the_performance_of_volatility-managed_portfolios
- https://lbsresearch.london.edu/id/eprint/3716/
- https://globalresearchspace.com/space?star=W7240227281
- https://content.scirp.org/pdf/tel_2018102515432009.pdf
- https://studylib.net/doc/25693786/post-earnings-announcement-drift-anomaly-in-india-
- https://www.valueresearchonline.com/stories/230032/low-volatility-index-funds-fell-more-than-market/
- https://www.vbu.ac.in/ftpwebapps/vbu/resources/vbu_web/dept/mba/Dr.%20Sitaram%20Pandey%20Journal%208.pdf
- https://researchers.westernsydney.edu.au/en/publications/does-profitability-explain-the-low-risk-anomaly-in-india/
- https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7010198
- https://theschrodingercat.substack.com/p/the-market-gives-during-the-night
- https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3672953
- https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2398195
- https://ideas.repec.org/a/rfb/journl/v15y2023i2p101-118.html
- https://researchgate.net/publication/271854590_Managerial_Finance_Associated_effects_of_index_composition_changes_an_evidence_from_the_SP_CNX_Nifty_50_index
- https://www.academia.edu/63952708/Price_and_Volume_Effects_of_NIFTY_50_Index_Reorganization
- https://www.cboe.com/us/indices/dashboard/bxm/
- https://www.niftyindices.com/indices/equity/strategy-indices
- https://www.researchgate.net/publication/385298415_A_Multifactor_Perspective_on_Volatility-Managed_Portfolios
- https://www.researchgate.net/publication/381805043_Analytical_Study_of_Short_Straddle_and_Short_Strangle
- https://javiermeseguer.me/wiki/econometrics/sources/harvey-liu-zhu-2016/
- https://www.efmaefm.org/0efmameetings/EFMA%20ANNUAL%20MEETINGS/2008-Athens/papers/Wang5.pdf
- https://www.researchgate.net/publication/302561929_and_the_Cross-Section_of_Expected_Returns
- https://www.sarkaritel.com/sebi-study-under-30-traders-fno-losses-fy26/
