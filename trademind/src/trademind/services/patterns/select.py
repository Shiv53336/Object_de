"""T26 step 3: pick pattern words on past years only, judge them on the next year (D41).

For each test year Y, a word (long side) is picked when, among occurrences confirmed before
Y - `EMBARGO_DAYS` (so no training trade can still be open in Y), it has at least `MIN_TRAIN`
occurrences, mean net R above zero, and a positive mean in at least 2/3 of the training years
with `MIN_YEAR` or more occurrences. In Y, every occurrence of a picked word is taken.

The whole procedure is one hypothesis in the research ledger. It passes on the pooled test-year
trades: enough trades, a day-block bootstrap lower bound above zero with Bonferroni over every
hypothesis in the ledger, positive in at least 2/3 of test years, and better than taking every
long occurrence in at least 2/3 of test years.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from fractions import Fraction

import numpy as np
import pandas as pd

from trademind.services.learning.metrics import max_drawdown
from trademind.services.learning.validation import day_block_lower_bound
from trademind.shared.config import ValidationConfig

VERSION = "1"
FIRST_TEST_YEAR = 2016
EMBARGO_DAYS = 45
MIN_TRAIN = 100
MIN_YEAR = 10
MIN_TOTAL = 100
SHARE = Fraction(2, 3)


def settings() -> dict:
    return {
        "version": VERSION,
        "side": "LONG",
        "first_test_year": FIRST_TEST_YEAR,
        "embargo_days": EMBARGO_DAYS,
        "min_train": MIN_TRAIN,
        "min_year": MIN_YEAR,
        "share": str(SHARE),
    }


def settings_hash(word_settings: dict) -> str:
    text = json.dumps({**settings(), "words": word_settings}, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def pick_words(train: pd.DataFrame) -> list[str]:
    """Words that held up in the training occurrences (one side)."""
    t = train.assign(year=pd.to_datetime(train["confirmed"]).dt.year)
    out = []
    for word, g in t.groupby("word", sort=True):
        if len(g) < MIN_TRAIN or g["net_r"].mean() <= 0:
            continue
        by_year = g.groupby("year")["net_r"].agg(["count", "mean"])
        counted = by_year[by_year["count"] >= MIN_YEAR]
        if len(counted) and Fraction(int((counted["mean"] > 0).sum()), len(counted)) >= SHARE:
            out.append(str(word))
    return out


@dataclass
class TestYear:
    year: int
    picked: list[str]
    all_n: int
    all_mean: float
    kept_n: int
    kept_mean: float | None


@dataclass
class WalkForward:
    years: list[TestYear] = field(default_factory=list)
    kept: pd.DataFrame = field(default_factory=pd.DataFrame)


CONTEXTS = ("none", "level", "trend_strong", "votes", "oi_buildup", "pcr_mood")
STRONG_TOUCHES = 2  # earlier turns at the level, so 3+ touches with this one (D43)


def with_context(occ: pd.DataFrame, context: str) -> pd.DataFrame:
    """`level` (step 5, D42): each word is split by whether the turn happened at a visible level,
    `@L` with one or more earlier turns within half an ATR, `@-` without."""
    if context == "none":
        return occ
    if context == "level":
        tag = np.where(occ["level_touches"] >= 1, " @L", " @-")
        return occ.assign(word=occ["word"].astype(str) + tag)
    raise ValueError(f"unknown context {context!r}; expected one of {CONTEXTS}")


def rule_trend_strong(occ: pd.DataFrame) -> pd.Series:
    """D43: the Nifty 50 closed above its 200-day average on the confirmation day, and the turn is at
    a strong level (3+ touches with this one). Needs columns `market_up` and `level_touches`."""
    return occ["market_up"].astype(bool) & (occ["level_touches"] >= STRONG_TOUCHES)


MIN_VOTES = 2  # D45: of shape, strong level, stock trend, market trend


def votes(occ: pd.DataFrame, picks: dict[int, list[str]]) -> pd.DataFrame:
    """D45: four yes/no signals per occurrence, each one vote. `picks` maps a test year to the words
    step 3 picked for it from earlier years only. Needs `stock_up`, `market_up`, `level_touches`."""
    years = pd.to_datetime(occ["confirmed"]).dt.year
    shape = [w in picks.get(int(y), ()) for w, y in zip(occ["word"], years, strict=True)]
    v = pd.DataFrame(
        {
            "shape": shape,
            "level": occ["level_touches"] >= STRONG_TOUCHES,
            "stock_up": occ["stock_up"].astype(bool),
            "market_up": occ["market_up"].astype(bool),
        },
        index=occ.index,
    )
    v["votes"] = v[["shape", "level", "stock_up", "market_up"]].sum(axis=1)
    return v


def fixed_rule(occ: pd.DataFrame, holdout_start: date, keep: pd.Series) -> WalkForward:
    """A rule fixed in advance (nothing is fitted): in each test year, take every long occurrence the
    rule keeps. `all_*` stays every long occurrence, so the gate asks whether the rule adds value."""
    longs = occ["side"] == "LONG"
    d = occ[longs].assign(keep=keep[longs].to_numpy())
    d["confirmed"] = pd.to_datetime(d["confirmed"]).dt.date
    if len(d) and d["confirmed"].max() >= holdout_start:
        raise ValueError(f"occurrences reach the holdout ({holdout_start}); rebuild them to end before it")
    d["year"] = [c.year for c in d["confirmed"]]
    res = WalkForward()
    kept = []
    for y in range(FIRST_TEST_YEAR, max(d["year"], default=FIRST_TEST_YEAR - 1) + 1):
        test = d[d["year"] == y]
        k = test[test["keep"]]
        all_mean = float(test["net_r"].mean()) if len(test) else math.nan
        res.years.append(
            TestYear(y, ["rule"], len(test), all_mean, len(k), float(k["net_r"].mean()) if len(k) else None)
        )
        kept.append(k)
    res.kept = pd.concat(kept) if kept else d.iloc[:0]
    return res


def walk_forward(
    occ: pd.DataFrame,
    holdout_start: date,
    context: str = "none",
    sides: tuple[str, ...] = ("LONG",),
    first_test_year: int = FIRST_TEST_YEAR,
) -> WalkForward:
    """Occurrences of the given sides (daily: long only; intraday: both, each word judged per side).
    Refuses a table that reaches the holdout."""
    d = with_context(occ[occ["side"].isin(sides)], context).copy()
    if len(sides) > 1:
        d["word"] = d["side"].astype(str) + " " + d["word"].astype(str)
    d["confirmed"] = pd.to_datetime(d["confirmed"]).dt.date
    if len(d) and d["confirmed"].max() >= holdout_start:
        raise ValueError(f"occurrences reach the holdout ({holdout_start}); rebuild them to end before it")
    d["year"] = [c.year for c in d["confirmed"]]
    res = WalkForward()
    kept = []
    for y in range(first_test_year, max(d["year"], default=first_test_year - 1) + 1):
        cutoff = date(y, 1, 1) - timedelta(days=EMBARGO_DAYS)
        picked = pick_words(d[d["confirmed"] < cutoff])
        test = d[d["year"] == y]
        k = test[test["word"].isin(picked)]
        res.years.append(
            TestYear(
                y,
                picked,
                len(test),
                float(test["net_r"].mean()) if len(test) else math.nan,
                len(k),
                float(k["net_r"].mean()) if len(k) else None,
            )
        )
        kept.append(k)
    res.kept = pd.concat(kept) if kept else d.iloc[:0]
    return res


def gate(wf: WalkForward, k: int, v: ValidationConfig) -> dict:
    r = wf.kept["net_r"].to_numpy(dtype=float)
    days = np.asarray(wf.kept["confirmed"]) if len(r) else np.array([])
    confidence = 1 - 0.05 / max(1, k)
    lb = (
        day_block_lower_bound(r, days, confidence, v.bootstrap_resamples, v.bootstrap_seed)
        if len(r)
        else math.nan
    )
    counted = [y for y in wf.years if y.kept_n >= MIN_YEAR]
    pos = sum(1 for y in counted if (y.kept_mean or 0) > 0)
    beat = sum(1 for y in counted if (y.kept_mean or 0) > y.all_mean)
    checks = {
        "trades": (len(r), len(r) >= MIN_TOTAL),
        "lower_bound_r": (lb, bool(not math.isnan(lb) and lb > 0)),
        "positive_years": (f"{pos}/{len(counted)}", bool(counted) and Fraction(pos, len(counted)) >= SHARE),
        "beats_all_longs_years": (
            f"{beat}/{len(counted)}",
            bool(counted) and Fraction(beat, len(counted)) >= SHARE,
        ),
    }
    return {
        "trades": len(r),
        "mean_r": float(r.mean()) if len(r) else math.nan,
        "win_rate": float((r > 0).mean()) if len(r) else math.nan,
        "max_drawdown_r": max_drawdown(r) if len(r) else math.nan,
        "confidence": confidence,
        "k": k,
        "checks": checks,
        "passed": all(ok for _, ok in checks.values()),
    }


def format_report(wf: WalkForward, g: dict) -> str:
    lines = [
        "| test year | words picked | all longs n | all longs mean R | kept n | kept mean R |",
        "|---|---|---|---|---|---|",
    ]
    for y in wf.years:
        km = "-" if y.kept_mean is None else f"{y.kept_mean:+.3f}"
        lines.append(f"| {y.year} | {len(y.picked)} | {y.all_n} | {y.all_mean:+.3f} | {y.kept_n} | {km} |")
    c = g["checks"]
    lines += [
        "",
        f"Pooled test years: {g['trades']} trades, win rate {g['win_rate']:.1%}, mean net R "
        f"{g['mean_r']:+.3f}, max drawdown {g['max_drawdown_r']:.1f}R",
        f"- trades >= {MIN_TOTAL}: {c['trades'][0]} {'OK' if c['trades'][1] else 'FAIL'}",
        f"- lower bound of mean R at {g['confidence']:.4f} (k={g['k']}): {c['lower_bound_r'][0]:+.3f} "
        f"{'OK' if c['lower_bound_r'][1] else 'FAIL'}",
        f"- positive years: {c['positive_years'][0]} {'OK' if c['positive_years'][1] else 'FAIL'}",
        f"- better than all longs: {c['beats_all_longs_years'][0]} "
        f"{'OK' if c['beats_all_longs_years'][1] else 'FAIL'}",
        f"\nVERDICT: {'PASS' if g['passed'] else 'FAIL'}",
    ]
    counts: dict[str, int] = {}
    for y in wf.years:
        for w in y.picked:
            counts[w] = counts.get(w, 0) + 1
    if counts:
        lines += ["", "Words picked most often (years picked):"]
        lines += [f"- {w}: {n}" for w, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))[:15]]
    return "\n".join(lines)
