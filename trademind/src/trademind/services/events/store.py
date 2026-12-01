"""Event table files and the first summary (T24 Output).

One Parquet file per calendar quarter, `data/events/<year>-Q<n>.parquet`, holding every detector
and timeframe, with a JSON sidecar recording what built it. A quarter is the unit of resuming:
it loads about 5 months of 1-minute data for about 100 stocks, which fits a laptop's memory.
"""

from __future__ import annotations

import json
import os
from datetime import date, timedelta
from pathlib import Path

import pandas as pd


def quarters(start: date, end: date) -> list[tuple[str, date, date]]:
    """(name, first, last) calendar quarters covering [start, end], clipped to it."""
    out = []
    y, q = start.year, (start.month - 1) // 3 + 1
    while True:
        a = date(y, 3 * q - 2, 1)
        b = (date(y + (q == 4), 1 if q == 4 else 3 * q + 1, 1)) - timedelta(days=1)
        if a > end:
            return out
        out.append((f"{y}-Q{q}", max(a, start), min(b, end)))
        y, q = (y + 1, 1) if q == 4 else (y, q + 1)


def chunk_path(root: Path, name: str) -> Path:
    return root / f"{name}.parquet"


def read_meta(root: Path, name: str) -> dict | None:
    p = root / f"{name}.json"
    if not p.exists() or not chunk_path(root, name).exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def write_chunk(root: Path, name: str, df: pd.DataFrame, meta: dict) -> None:
    """Atomic: the Parquet file first, then the sidecar that marks the chunk done."""
    root.mkdir(parents=True, exist_ok=True)
    p = chunk_path(root, name)
    tmp = p.with_name(f"{p.name}.tmp-{os.getpid()}")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, p)
    side = root / f"{name}.json"
    tmp = side.with_name(f"{side.name}.tmp-{os.getpid()}")
    tmp.write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8", newline="\n")
    os.replace(tmp, side)


def read_events(root: Path) -> pd.DataFrame:
    files = sorted(p for p in root.glob("*-Q*.parquet") if read_meta(root, p.stem) is not None)
    if not files:
        return pd.DataFrame()
    return pd.concat([pd.read_parquet(p) for p in files], ignore_index=True)


def summary(df: pd.DataFrame) -> str:
    """Events, labelled share, win rate and mean R per detector, timeframe and year, before any
    model. Mean net R far below zero everywhere is a warning before T25 starts."""
    if df.empty:
        return "no events built yet: run `trademind events build`"
    d = df.assign(year=pd.to_datetime(df["ts"]).dt.year, labelled=df["net_r"].notna())
    lines = ["| detector | tf | year | events | labelled | win rate | mean gross R | mean net R |",
             "|---|---|---|---|---|---|---|---|"]
    keys = ["detector", "timeframe", "year"]
    for (det, tf, yr), g in d.groupby(keys, sort=True):
        lab = g[g["labelled"]]
        win = f"{lab['win'].astype(bool).mean():.1%}" if len(lab) else "-"
        gr = f"{lab['gross_r'].mean():+.3f}" if len(lab) else "-"
        nr = f"{lab['net_r'].mean():+.3f}" if len(lab) else "-"
        lines.append(f"| {det} | {tf} | {yr} | {len(g)} | {len(lab) / len(g):.0%} | {win} | {gr} | {nr} |")
    lines += ["", "| detector | tf | events | win rate | mean gross R | mean cost R | mean net R |",
              "|---|---|---|---|---|---|---|"]
    for (det, tf), g in d.groupby(["detector", "timeframe"], sort=True):
        lab = g[g["labelled"]]
        if not len(lab):
            continue
        win, gr = lab["win"].astype(bool).mean(), lab["gross_r"].mean()
        cr, nr = lab["cost_r"].mean(), lab["net_r"].mean()
        lines.append(f"| {det} | {tf} | {len(g)} | {win:.1%} | {gr:+.3f} | {cr:.3f} | {nr:+.3f} |")
    rej = d.loc[~d["labelled"], "reject_reason"].fillna("not filled").value_counts().head(5)
    lines += ["", "Unlabelled events by reason: "
              + (", ".join(f"{k} {v}" for k, v in rej.items()) if len(rej) else "none")]
    return "\n".join(lines)
