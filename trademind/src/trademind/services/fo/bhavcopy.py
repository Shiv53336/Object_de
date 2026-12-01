"""NSE F&O bhavcopy: daily open interest and put-call ratios per underlying (T29).

Two file formats: the legacy `fo{DD}{MON}{YYYY}bhav.csv.zip` (to July 2024) and the UDiFF
`BhavCopy_NSE_FO_0_0_0_{YYYYMMDD}_F_0000.csv.zip` (from 2024). Both are read in memory (the zip
is never extracted to disk, and only CSV is parsed) and condensed to one row per underlying per
day. The raw files are not kept.
"""

from __future__ import annotations

import io
import zipfile
from datetime import date

import pandas as pd

LEGACY = "https://nsearchives.nseindia.com/content/historical/DERIVATIVES/{y}/{mon}/fo{d}{mon}{y}bhav.csv.zip"
UDIFF = "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{ymd}_F_0000.csv.zip"
UDIFF_FROM = date(2024, 7, 8)  # NSE discontinued the legacy file from this date

KIND = {
    "FUTIDX": "FUT",
    "FUTSTK": "FUT",
    "OPTIDX": "OPT",
    "OPTSTK": "OPT",
    "IDF": "FUT",
    "STF": "FUT",
    "IDO": "OPT",
    "STO": "OPT",
}
INDEX_TYPES = {"FUTIDX", "OPTIDX", "IDF", "IDO"}


def urls_for(day: date) -> list[str]:
    """Most likely URL first; the other format as a fallback."""
    mon = day.strftime("%b").upper()
    legacy = LEGACY.format(y=day.year, mon=mon, d=f"{day.day:02d}")
    udiff = UDIFF.format(ymd=day.strftime("%Y%m%d"))
    return [udiff, legacy] if day >= UDIFF_FROM else [legacy, udiff]


def read_zip(content: bytes) -> pd.DataFrame:
    """Contracts of one day in a common shape: kind (FUT/OPT), index (bool), symbol, expiry, strike,
    opt (CE/PE/""), close, oi, chg_oi, volume."""
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise ValueError(f"expected one CSV in the zip, found {z.namelist()}")
        raw = pd.read_csv(io.BytesIO(z.read(names[0])), dtype=str, encoding="utf-8")
    raw.columns = [c.strip() for c in raw.columns]
    if "INSTRUMENT" in raw.columns:
        typ = raw["INSTRUMENT"].str.strip()
        df = pd.DataFrame(
            {
                "type": typ,
                "symbol": raw["SYMBOL"].str.strip(),
                "expiry": pd.to_datetime(raw["EXPIRY_DT"].str.strip(), format="%d-%b-%Y"),
                "strike": raw["STRIKE_PR"],
                "opt": raw["OPTION_TYP"].str.strip(),
                "open": raw["OPEN"],
                "high": raw["HIGH"],
                "low": raw["LOW"],
                "close": raw["CLOSE"],
                "oi": raw["OPEN_INT"],
                "chg_oi": raw["CHG_IN_OI"],
                "volume": raw["CONTRACTS"],
            }
        )
    elif "FinInstrmTp" in raw.columns:
        typ = raw["FinInstrmTp"].str.strip()
        df = pd.DataFrame(
            {
                "type": typ,
                "symbol": raw["TckrSymb"].str.strip(),
                "expiry": pd.to_datetime(raw["XpryDt"].str.strip(), format="%Y-%m-%d"),
                "strike": raw["StrkPric"],
                "opt": raw["OptnTp"].fillna("").str.strip(),
                "open": raw["OpnPric"],
                "high": raw["HghPric"],
                "low": raw["LwPric"],
                "close": raw["ClsPric"],
                "oi": raw["OpnIntrst"],
                "chg_oi": raw["ChngInOpnIntrst"],
                "volume": raw["TtlTradgVol"],
            }
        )
    else:
        raise ValueError("unknown F&O bhavcopy format")
    df = df[df["type"].isin(KIND)].copy()
    df["kind"] = df["type"].map(KIND)
    df["index"] = df["type"].isin(INDEX_TYPES)
    for c in ("strike", "open", "high", "low", "close", "oi", "chg_oi", "volume"):
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
    df.loc[df["kind"] == "FUT", "opt"] = ""
    return df.drop(columns=["type"]).reset_index(drop=True)


def condense(df: pd.DataFrame, day: date) -> pd.DataFrame:
    """One row per underlying: futures OI (all expiries) and its change, near-month futures close,
    call and put OI and volume (all expiries and the nearest expiry), PCRs, and for each underlying
    the nearest expiry's strikes with the most call OI and the most put OI (the walls)."""
    key = ["symbol", "index"]
    out = pd.DataFrame(index=df[key].drop_duplicates().set_index(key).sort_index().index)
    fut, opt = df[df["kind"] == "FUT"], df[df["kind"] == "OPT"]
    g = fut.groupby(key)
    out["fut_oi"] = g["oi"].sum()
    out["fut_chg_oi"] = g["chg_oi"].sum()
    out["fut_close"] = fut.sort_values("expiry", kind="stable").groupby(key)["close"].first()
    for side, name in (("CE", "ce"), ("PE", "pe")):
        s = opt[opt["opt"] == side].groupby(key)
        out[f"{name}_oi"] = s["oi"].sum()
        out[f"{name}_chg_oi"] = s["chg_oi"].sum()
        out[f"{name}_vol"] = s["volume"].sum()
    near = opt.groupby(key)["expiry"].min()
    o = opt.join(near.rename("near"), on=key)
    o = o[o["expiry"] == o["near"]]
    out["near_expiry"] = near.dt.date
    for side, name, wall in (("CE", "ce", "call_wall"), ("PE", "pe", "put_wall")):
        s = o[o["opt"] == side]
        out[f"{name}_oi_near"] = s.groupby(key)["oi"].sum()
        pos = s[s["oi"] > 0]
        first_max = pos.loc[pos.groupby(key)["oi"].idxmax()]  # the first strike with the most OI
        out[wall] = first_max.set_index(key)["strike"].astype(float)
    sums = [c for c in out.columns if c.endswith(("_oi", "_chg_oi", "_vol", "_oi_near"))]
    out[sums] = out[sums].fillna(0.0)
    out = out.reset_index().rename(columns={"index": "is_index"})
    out.insert(0, "date", day)
    out["near_expiry"] = out["near_expiry"].where(out["near_expiry"].notna(), None)
    out["pcr_oi"] = (out["pe_oi"] / out["ce_oi"]).where(out["ce_oi"] > 0)
    out["pcr_oi_near"] = (out["pe_oi_near"] / out["ce_oi_near"]).where(out["ce_oi_near"] > 0)
    out["pcr_vol"] = (out["pe_vol"] / out["ce_vol"]).where(out["ce_vol"] > 0)
    cols = [
        "date",
        "symbol",
        "is_index",
        "fut_oi",
        "fut_chg_oi",
        "fut_close",
        "ce_oi",
        "pe_oi",
        "ce_chg_oi",
        "pe_chg_oi",
        "ce_vol",
        "pe_vol",
        "near_expiry",
        "ce_oi_near",
        "pe_oi_near",
        "call_wall",
        "put_wall",
        "pcr_oi",
        "pcr_oi_near",
        "pcr_vol",
    ]
    return out[cols]


def fetch_raw(client, day: date) -> pd.DataFrame | None:  # type: ignore[no-untyped-def]
    """Every contract of the day (read_zip shape), or None when NSE has no file (both formats tried)."""
    for url in urls_for(day):
        r = client.get(url)
        if r.status_code == 200 and r.content[:2] == b"PK":
            return read_zip(r.content)
    return None


def fetch_day(client, day: date) -> pd.DataFrame | None:  # type: ignore[no-untyped-def]
    """The condensed day, or None when NSE has no file for it."""
    raw = fetch_raw(client, day)
    return None if raw is None else condense(raw, day)


INDEX_OPTIONS = ("NIFTY", "BANKNIFTY")
NEAR_PCT = 0.10  # keep strikes within 10% of the nearest future's close


def index_options(df: pd.DataFrame, day: date, symbols: tuple[str, ...] = INDEX_OPTIONS) -> pd.DataFrame:
    """Index options of the two nearest expiries with strikes near the money: date, symbol, expiry,
    strike, opt, open, high, low, close, volume, oi, and the nearest future's close (`fut_close`)."""
    out = []
    for sym in symbols:
        g = df[(df["symbol"] == sym) & df["index"]]
        fut = g[g["kind"] == "FUT"].sort_values("expiry")
        opt = g[g["kind"] == "OPT"]
        if fut.empty or opt.empty:
            continue
        ref = float(fut["close"].iloc[0])
        exps = sorted(opt["expiry"].unique())[:2]
        near = opt[opt["expiry"].isin(exps) & ((opt["strike"] - ref).abs() <= NEAR_PCT * ref)]
        out.append(near.assign(date=day, fut_close=ref))
    if not out:
        return pd.DataFrame()
    r = pd.concat(out, ignore_index=True)
    r["expiry"] = r["expiry"].dt.date
    cols = [
        "date",
        "symbol",
        "expiry",
        "strike",
        "opt",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "oi",
        "fut_close",
    ]
    return r[cols].reset_index(drop=True)
