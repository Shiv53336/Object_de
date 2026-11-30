# Nifty 100 membership by date (T21, D35)

`nifty100.csv` lists every stock that was in the Nifty 100 at any time from 2009-01-01 to 2026-12-01, one row per spell in the index:
- `from` is the first day of the spell and `to` the last; an empty `to` means a current member.
- `symbol` is today's NSE symbol, with renames such as ZOMATO→ETERNAL and MCDOWELL-N→UNITDSPR followed through NSE's `symbolchange.csv`.
- `kite_symbol` is empty when Kite doesn't list the stock any more.

Swing research uses this file only after the owner reviews it and sets `swing.universe: universe/nifty100.csv` in `settings.yaml`.

## How it was built (2026-12-01)

The file was rebuilt **backwards from today's list**, applying each change in reverse.

1. **Today's members:** `ind_nifty100list.csv` from niftyindices.com: 100 stocks.
2. **Changes from Aug 2020 to Nov 2026:** NSE Indices press releases, listed at niftyindices.com/press-release. The Nifty 100 section is read where the release has one. Otherwise the change is Nifty 50 plus Nifty Next 50, with moves between the two cancelling out. There were 16 events: 13 six-monthly reviews and 3 one-off replacements (2021-06 Gland for Motherson Sumi, 2022-08 LIC and Tata Power for NMDC and Piramal Enterprises, 2023-07 HDFC merger).
3. **The September 2021 review** is a scanned PDF with no text. It's taken from Business Standard's report of 2021-08-24 (Nifty Next 50: in BANKBARODA, CHOLAFIN, JINDALSTEL, PIIND, SAIL; out ABBOTINDIA, ALKEM, MRF, PETRONET, UBL), effective 2021-09-30.
4. **Changes from Jan 2009 to Jul 2020:** NSE's `IndexInclExcl.xls`, the "Nifty 100" sheet, with 35 event dates. It names companies, not symbols. Names were matched to symbols using the name and symbol pairs printed in 314 press releases and in NSE's `EQUITY_L.csv`, with 12 matched by hand (for example Sesa Goa = SESAGOA, United Phosphorus = UNIPHOS).

## Check

At every one of the 51 event dates, every stock added was a member afterwards and every stock removed was not. The index then had exactly **100 members on every day from 2009 to today**, with no exceptions and no adjustments. A wrongly matched name or a missed review would almost always break that chain. `trademind universe check` repeats the member count from the file.

## Known limits

- **Tata Motors DVR shares** (TATAMTRDVR, a second share class, in the index 2009-2016 and 2023-09-29..2024-08-29) are left out. The ordinary shares were a member throughout, and Kite has no data for the DVR shares.
- **Temporary members are left out**, for example a demerged company held in the index for a few days before removal, such as Jio Financial Services in July 2023. Each lasted days, not months.
- **Survivorship gap:** 28 spells (22 stocks) have no Kite data. They're mostly mergers and delistings from 2009-2016: HDFC, Ranbaxy, Cairn India, IDFC, Reliance Capital, Reliance Communications and others. `trademind universe check` measures their share of member-days by year once the daily data is downloaded.
  - **Possible Kite listings:** Kite still lists three of them in a restricted series (RCOM-BE, RELINFRA-BE, HDIL-BZ), and Piramal Enterprises may now be PIRAMALFIN. It isn't yet checked whether those serve the old history.
- **Six-monthly upkeep:** add the new review's rows (close the leavers' spells, add the joiners) and run `trademind universe check`. A changed file changes the universe id, and therefore the config hash, so earlier research runs no longer match for `validate`.
