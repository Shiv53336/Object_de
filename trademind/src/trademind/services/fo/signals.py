"""T29: open-interest signals from the condensed F&O table (D46).

Every value for a day uses only that day's and earlier files: a bhavcopy is published after the
close, and the trades these signals feed enter at the next open.
"""

from __future__ import annotations

import pandas as pd

JUMP = 0.25         # a futures close this far from the day before marks a corporate action
BUILDUP_DAYS = 3    # test A window
PCR_WINDOW, PCR_MIN = 250, 120
GAIN_RET, GAIN_OI = 0.02, 0.10


def per_symbol(fo: pd.DataFrame) -> pd.DataFrame:
    """Stocks only, sorted by symbol and date, with daily futures return, OI change and the
    corporate-action flag."""
    d = fo[~fo["is_index"]].copy()
    d["date"] = pd.to_datetime(d["date"]).dt.date
    d = d.sort_values(["symbol", "date"]).reset_index(drop=True)
    g = d.groupby("symbol", sort=False)
    d["ret1"] = d["fut_close"] / g["fut_close"].shift(1) - 1
    d["oi1"] = d["fut_oi"] / g["fut_oi"].shift(1) - 1
    d["jump"] = d["ret1"].abs() > JUMP
    return d


def long_buildup(d: pd.DataFrame, days: int = BUILDUP_DAYS) -> pd.DataFrame:
    """Test A: (symbol, date, buildup): futures close and total futures OI both higher than
    `days` sessions earlier, with no corporate action in between."""
    g = d.groupby("symbol", sort=False)
    ret = d["fut_close"] / g["fut_close"].shift(days) - 1
    oi = d["fut_oi"] / g["fut_oi"].shift(days) - 1
    jump = g["jump"].transform(lambda s: s.rolling(days, min_periods=days).max()).fillna(1).astype(bool)
    ok = (ret > 0) & (oi > 0) & ~jump
    return pd.DataFrame({"symbol": d["symbol"], "date": d["date"], "buildup": ok.fillna(False)})


def pcr_mood(fo: pd.DataFrame, symbol: str = "NIFTY") -> pd.Series:
    """Test B: date -> the index PCR (OI, all expiries) above its median over the last sessions."""
    n = fo[fo["symbol"] == symbol].copy()
    n["date"] = pd.to_datetime(n["date"]).dt.date
    s = n.sort_values("date").set_index("date")["pcr_oi"]
    med = s.rolling(PCR_WINDOW, min_periods=PCR_MIN).median()
    return (s > med) & med.notna()


def oi_gainers(d: pd.DataFrame) -> pd.DataFrame:
    """Test C: (symbol, date) where the futures close rose GAIN_RET+ and futures OI GAIN_OI+ from the
    previous session, not on a corporate-action day."""
    hit = (d["ret1"] >= GAIN_RET) & (d["oi1"] >= GAIN_OI) & ~d["jump"]
    return d.loc[hit, ["symbol", "date", "ret1", "oi1"]].reset_index(drop=True)
