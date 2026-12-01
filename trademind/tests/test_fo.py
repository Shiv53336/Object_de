# ruff: noqa: E501  (real bhavcopy header lines in the samples)
"""T29: NSE F&O bhavcopy parsing and daily condensing (both file formats)."""

from __future__ import annotations

import io
import zipfile
from datetime import date

import pytest

from trademind.services.fo.bhavcopy import condense, read_zip, urls_for

LEGACY = """INSTRUMENT,SYMBOL,EXPIRY_DT,STRIKE_PR,OPTION_TYP,OPEN,HIGH,LOW,CLOSE,SETTLE_PR,CONTRACTS,VAL_INLAKH,OPEN_INT,CHG_IN_OI,TIMESTAMP,
FUTIDX,NIFTY,28-Jan-2016,0,XX,1,1,1,7800,7800,100,1,1000,50,04-JAN-2016,
FUTIDX,NIFTY,25-Feb-2016,0,XX,1,1,1,7820,7820,10,1,200,-10,04-JAN-2016,
OPTIDX,NIFTY,28-Jan-2016,8000,CE,1,1,1,40,40,500,1,3000,300,04-JAN-2016,
OPTIDX,NIFTY,28-Jan-2016,8200,CE,1,1,1,10,10,400,1,5000,100,04-JAN-2016,
OPTIDX,NIFTY,28-Jan-2016,7500,PE,1,1,1,12,12,300,1,6000,-200,04-JAN-2016,
OPTIDX,NIFTY,28-Jan-2016,7700,PE,1,1,1,30,30,200,1,2000,0,04-JAN-2016,
OPTIDX,NIFTY,25-Feb-2016,8000,CE,1,1,1,90,90,50,1,1000,0,04-JAN-2016,
FUTSTK,ABC,28-Jan-2016,0,XX,1,1,1,100,100,5,1,700,70,04-JAN-2016,
OPTSTK,ABC,28-Jan-2016,100,PE,1,1,1,3,3,9,1,400,40,04-JAN-2016,
"""

UDIFF = """TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4
2024-08-09,2024-08-09,FO,NSE,IDF,1,,NIFTY,,2024-08-29,2024-08-29,,,X,1,1,1,24400,1,1,1,1,1000,-100,10,1,1,F1,25,,,,,
2024-08-09,2024-08-09,FO,NSE,IDO,2,,NIFTY,,2024-08-14,2024-08-14,25000,CE,X,1,1,1,5,1,1,1,1,4000,10,10,1,1,F1,25,,,,,
2024-08-09,2024-08-09,FO,NSE,IDO,3,,NIFTY,,2024-08-14,2024-08-14,23000,PE,X,1,1,1,5,1,1,1,1,6000,10,30,1,1,F1,25,,,,,
"""


def zipped(name: str, text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, text)
    return buf.getvalue()


def test_legacy_file_condensed() -> None:
    c = condense(read_zip(zipped("fo04JAN2016bhav.csv", LEGACY)), date(2016, 1, 4)).set_index("symbol")
    n = c.loc["NIFTY"]
    assert n["is_index"] and n["fut_oi"] == 1200 and n["fut_chg_oi"] == 40 and n["fut_close"] == 7800
    assert (n["ce_oi"], n["pe_oi"]) == (9000, 8000)
    assert n["pcr_oi"] == pytest.approx(8000 / 9000)
    assert (n["ce_oi_near"], n["pe_oi_near"]) == (8000, 8000) and n["pcr_oi_near"] == pytest.approx(1.0)
    assert (n["call_wall"], n["put_wall"]) == (8200, 7500)
    assert n["pcr_vol"] == pytest.approx(500 / 950)
    a = c.loc["ABC"]
    assert not a["is_index"] and a["fut_oi"] == 700 and a["pe_oi"] == 400 and a["ce_oi"] == 0
    assert a["pcr_oi"] != a["pcr_oi"]                      # no calls: NaN, not a division error


def test_udiff_file_condensed() -> None:
    c = condense(read_zip(zipped("BhavCopy.csv", UDIFF)), date(2024, 8, 9)).set_index("symbol")
    n = c.loc["NIFTY"]
    assert n["fut_oi"] == 1000 and n["fut_chg_oi"] == -100 and n["fut_close"] == 24400
    assert n["pcr_oi"] == pytest.approx(1.5) and (n["call_wall"], n["put_wall"]) == (25000, 23000)
    assert str(n["near_expiry"]) == "2024-08-14"


def test_unknown_format_and_bad_zip_are_refused() -> None:
    with pytest.raises(ValueError):
        read_zip(zipped("x.csv", "a,b\n1,2\n"))
    with pytest.raises(ValueError):
        read_zip(zipped("notes.txt", "hello"))


def test_urls_switch_format_in_july_2024() -> None:
    assert "fo04JAN2016bhav" in urls_for(date(2016, 1, 4))[0]
    assert "BhavCopy_NSE_FO_0_0_0_20240809" in urls_for(date(2024, 8, 9))[0]
    assert len(urls_for(date(2024, 5, 2))) == 2           # the other format is the fallback


# ---- D46 signals ----------------------------------------------------------------------------

import pandas as pd  # noqa: E402
import pytest  # noqa: E402,F811

from trademind.services.fo.signals import long_buildup, oi_gainers, pcr_mood, per_symbol  # noqa: E402


def fo_rows(sym, closes, ois, start="2020-01-01", is_index=False, pcr=None):
    days = pd.bdate_range(start, periods=len(closes)).date
    return pd.DataFrame({"date": days, "symbol": sym, "is_index": is_index, "fut_close": closes,
                         "fut_oi": ois, "pcr_oi": pcr if pcr is not None else [1.0] * len(closes)})


def test_long_buildup_needs_price_and_oi_up_over_three_sessions() -> None:
    fo = pd.concat([fo_rows("A", [100, 101, 102, 103, 102], [10, 11, 12, 13, 14]),
                    fo_rows("B", [100, 101, 102, 103, 104], [10, 9, 9, 8, 8])])
    lb = long_buildup(per_symbol(fo)).set_index(["symbol", "date"])["buildup"]
    assert list(lb.loc["A"]) == [False, False, False, True, True]   # day 5: 102 > 101, 14 > 11
    assert not lb.loc["B"].any()                                    # price up, OI down: short covering


def test_long_buildup_skips_corporate_actions() -> None:
    fo = fo_rows("A", [200, 202, 101, 102, 103, 104], [10, 11, 22, 23, 24, 25])   # 1:1 bonus on day 3
    lb = long_buildup(per_symbol(fo))["buildup"].tolist()
    assert lb == [False, False, False, False, False, True]             # windows with the jump are out


def test_pcr_mood_against_own_median() -> None:
    pcr = [1.0] * 130 + [1.5, 0.5]
    fo = fo_rows("NIFTY", [1.0] * 132, [1] * 132, is_index=True, pcr=pcr)
    m = pcr_mood(fo)
    assert not m.iloc[:119].any()                                       # under 120 sessions: no median
    assert m.iloc[-2] and not m.iloc[-1]


def test_oi_gainers_thresholds() -> None:
    fo = fo_rows("A", [100, 102.5, 103, 160], [100, 115, 116, 300])
    g = oi_gainers(per_symbol(fo))
    assert list(g["date"]) == [sorted(set(fo["date"]))[1]]             # +2.5% and +15%; day 4 is a jump


# ---- D49 expiry-day straddles ---------------------------------------------------------------

from trademind.services.fo.expiry import Leg, expiry_trades, straddle_result  # noqa: E402


def _costs():
    from trademind.shared.config import load_config
    return load_config("config").costs


def test_straddle_long_and_short_are_mirrors_before_costs() -> None:
    ce, pe = Leg(80.0, 150.0), Leg(75.0, 2.0)                  # index rallied: call up, put dies
    long = straddle_result(ce, pe, True, 50, _costs())
    short = straddle_result(ce, pe, False, 50, _costs())
    assert long["premium"] == 155.0
    assert long["gross_pts"] < 152 - 155 + 0.01 and short["gross_pts"] < 155 - 152 + 0.01   # slippage hurts both
    assert long["cost_pts"] > 0 and short["cost_pts"] > 0
    assert long["net_pts"] < 0 and long["net_pct"] == pytest.approx(long["net_pts"] / 155)


def _opts(rows):
    return pd.DataFrame(rows, columns=["date", "symbol", "expiry", "strike", "opt", "open", "close"])


def test_expiry_trades_atm_from_open_and_previous_close() -> None:
    d0, d1 = date(2024, 8, 7), date(2024, 8, 8)
    rows = [
        (d1, "NIFTY", d1, 24000, "CE", 60, 5), (d1, "NIFTY", d1, 24000, "PE", 55, 120),
        (d1, "NIFTY", d1, 24050, "CE", 35, 2), (d1, "NIFTY", d1, 24050, "PE", 85, 170),
        (d0, "NIFTY", d1, 24050, "CE", 90, 70), (d0, "NIFTY", d1, 24050, "PE", 95, 80),
        (d0, "NIFTY", d1, 24000, "CE", 110, 95), (d0, "NIFTY", d1, 24000, "PE", 70, 60),
    ]
    idx = pd.DataFrame({"open": [24030.0, 24010.0], "close": [24060.0, 23880.0]}, index=[d0, d1])
    a = expiry_trades(_opts(rows), idx, "NIFTY", "long_open_close", _costs())
    assert list(a["strike"]) == [24000] and (a.iloc[0]["ce_entry"], a.iloc[0]["pe_exit"]) == (60, 120)
    c = expiry_trades(_opts(rows), idx, "NIFTY", "short_prev_close", _costs())
    assert list(c["strike"]) == [24050]                       # previous close 24,060
    assert (c.iloc[0]["ce_entry"], c.iloc[0]["ce_exit"]) == (70, 2)


def test_expiry_trades_skip_untraded_legs() -> None:
    d1 = date(2024, 8, 8)
    rows = [(d1, "NIFTY", d1, 24000, "CE", 0, 5), (d1, "NIFTY", d1, 24000, "PE", 55, 120)]
    idx = pd.DataFrame({"open": [24010.0], "close": [23900.0]}, index=[d1])
    assert expiry_trades(_opts(rows), idx, "NIFTY", "long_open_close", _costs()).empty
