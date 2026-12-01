"""Which instruments T28 records (D48), from Kite's daily instruments dump.

- Stocks: today's index members that trade in F&O.
- Indices: NIFTY 50 and NIFTY BANK, plus each one's nearest future.
- Options: NIFTY's two nearest expiries and BANKNIFTY's nearest, `WIDTH` strikes either side of the
  at-the-money strike, chosen from the index price; re-centred when the index moves more than
  `RECENTER` strikes (new strikes are added, none are dropped).
"""

from __future__ import annotations

from datetime import date

import pandas as pd

from trademind.services.recording.recorder import Inst

INDICES = {"NIFTY 50": "NIFTY", "NIFTY BANK": "BANKNIFTY"}
EXPIRIES = {"NIFTY": 2, "BANKNIFTY": 1}
WIDTH = 20
RECENTER = 10


def _nfo(dump: pd.DataFrame, today: date) -> pd.DataFrame:
    d = dump[(dump["exchange"] == "NFO")].copy()
    d["expiry"] = pd.to_datetime(d["expiry"], errors="coerce").dt.date
    return d[d["expiry"] >= today]


def base_instruments(dump: pd.DataFrame, members: set[str], today: date) -> dict[int, Inst]:
    """Stocks (members with F&O), the two indices and their nearest futures."""
    nfo = _nfo(dump, today)
    fno_names = set(nfo.loc[nfo["instrument_type"] == "FUT", "name"])
    nse = dump[dump["exchange"] == "NSE"]
    out: dict[int, Inst] = {}
    for _, r in nse[nse["tradingsymbol"].isin(members & fno_names)].iterrows():
        out[int(r["instrument_token"])] = Inst(str(r["tradingsymbol"]), "stock")
    for idx, name in INDICES.items():
        hit = nse[nse["tradingsymbol"] == idx]
        if len(hit):
            out[int(hit["instrument_token"].iloc[0])] = Inst(idx, "index", name)
        fut = nfo[(nfo["name"] == name) & (nfo["instrument_type"] == "FUT")].sort_values("expiry")
        if len(fut):
            r = fut.iloc[0]
            out[int(r["instrument_token"])] = Inst(str(r["tradingsymbol"]), "fut", name, str(r["expiry"]))
    return out


def option_instruments(
    dump: pd.DataFrame, name: str, spot: float, today: date, width: int = WIDTH
) -> dict[int, Inst]:
    """Calls and puts of the nearest EXPIRIES[name] expiries, `width` strikes either side of spot."""
    nfo = _nfo(dump, today)
    opt = nfo[(nfo["name"] == name) & nfo["instrument_type"].isin(["CE", "PE"])]
    out: dict[int, Inst] = {}
    for exp in sorted(opt["expiry"].unique())[: EXPIRIES.get(name, 1)]:
        e = opt[opt["expiry"] == exp]
        strikes = sorted(e["strike"].unique())
        if not strikes:
            continue
        atm = min(range(len(strikes)), key=lambda k: (abs(strikes[k] - spot), strikes[k]))
        keep = set(strikes[max(0, atm - width) : atm + width + 1])
        for _, r in e[e["strike"].isin(keep)].iterrows():
            out[int(r["instrument_token"])] = Inst(
                str(r["tradingsymbol"]), "opt", name, str(exp), float(r["strike"]), str(r["instrument_type"])
            )
    return out


def strike_step(dump: pd.DataFrame, name: str, today: date) -> float:
    nfo = _nfo(dump, today)
    s = pd.Series(
        sorted(nfo[(nfo["name"] == name) & nfo["instrument_type"].isin(["CE", "PE"])]["strike"].unique())
    )
    d = s.diff().dropna()
    return float(d.mode().iloc[0]) if len(d) else 0.0


def needs_recenter(centre: float, spot: float, step: float, recenter: int = RECENTER) -> bool:
    return step > 0 and abs(spot - centre) > recenter * step
