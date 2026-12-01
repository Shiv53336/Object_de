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
