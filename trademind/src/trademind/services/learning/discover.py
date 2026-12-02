"""Walk-forward feature & rule discovery over labelled trade/event tables (zero new dependencies).

Strictly separates training years from each out-of-sample test year (with an embargo gap) and
refuses holdout dates. Supports:
  1. Single- and paired-feature rule discovery (human-readable thresholds learned on train only).
  2. Walk-forward L2-regularized (Ridge) linear scorer over continuous + boolean `f_*` features.
  3. MFE/MAE exit-profile diagnostics (cost drag, +1R/+1.5R/+2R reach, breakeven sensitivity).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

from trademind.shared.clock import IST
from trademind.shared.exceptions import HoldoutAccessError

DEFAULT_QUANTILES = (0.2, 0.33, 0.5, 0.67, 0.8)
NON_FEATURE_COLS = frozenset(
    {
        "event_id",
        "symbol",
        "ts",
        "confirmed",
        "date",
        "entry_ts",
        "exit_ts",
        "detector",
        "timeframe",
        "side",
        "detector_version",
        "stop",
        "target",
        "approved",
        "reject_reason",
        "universe_id",
        "net_r",
        "gross_r",
        "cost_r",
        "exit_reason",
        "mfe_r",
        "mae_r",
        "minutes_held",
        "win",
        "days_held",
        "entry",
        "exit",
        "status",
        "why",
    }
)


@dataclass(frozen=True)
class RuleSpec:
    col: str
    op: str  # ">=" | "<=" | "=="
    value: object

    def mask(self, df: pd.DataFrame) -> np.ndarray:
        s = df[self.col]
        if self.op == ">=":
            return (pd.to_numeric(s, errors="coerce") >= float(self.value)).fillna(False).to_numpy()
        if self.op == "<=":
            return (pd.to_numeric(s, errors="coerce") <= float(self.value)).fillna(False).to_numpy()
        return (s.astype(str) == str(self.value)).fillna(False).to_numpy()

    def label(self) -> str:
        name = self.col.removeprefix("f_")
        if isinstance(self.value, float):
            return f"{name} {self.op} {self.value:.3f}"
        return f"{name} {self.op} {self.value}"


@dataclass(frozen=True)
class CompositeRule:
    parts: tuple[RuleSpec, ...]

    def mask(self, df: pd.DataFrame) -> np.ndarray:
        out = np.ones(len(df), dtype=bool)
        for p in self.parts:
            out &= p.mask(df)
        return out

    def label(self) -> str:
        return " AND ".join(p.label() for p in self.parts)


@dataclass
class YearResult:
    year: int
    rule: str
    base_n: int
    base_mean_r: float
    kept_n: int
    kept_mean_r: float | None
    kept_win_rate: float | None


@dataclass
class DiscoveryReport:
    method: str
    years: list[YearResult] = field(default_factory=list)
    pooled_trades: pd.DataFrame = field(default_factory=pd.DataFrame)
    top_weights: list[tuple[str, float]] = field(default_factory=list)

    @property
    def mean_r(self) -> float:
        return float(self.pooled_trades["net_r"].mean()) if len(self.pooled_trades) else math.nan

    @property
    def win_rate(self) -> float:
        return float((self.pooled_trades["net_r"] > 0).mean()) if len(self.pooled_trades) else math.nan

    @property
    def positive_years(self) -> tuple[int, int]:
        counted = [y for y in self.years if y.kept_n >= 10 and y.kept_mean_r is not None]
        pos = sum(1 for y in counted if (y.kept_mean_r or 0.0) > 0)
        return pos, len(counted)

    @property
    def beat_base_years(self) -> tuple[int, int]:
        counted = [y for y in self.years if y.kept_n >= 10 and y.kept_mean_r is not None]
        beat = sum(1 for y in counted if (y.kept_mean_r or 0.0) > y.base_mean_r)
        return beat, len(counted)


def _date_series(df: pd.DataFrame) -> pd.Series:
    for col in ("ts", "confirmed", "date", "entry_ts"):
        if col in df.columns:
            s = pd.to_datetime(df[col])
            if s.dt.tz is not None:
                s = s.dt.tz_convert(IST)
            return s.dt.date
    raise ValueError("table has no date/timestamp column (expected ts, confirmed, date, or entry_ts)")


def prepare_table(df: pd.DataFrame, holdout_start: date) -> pd.DataFrame:
    """Filter to labelled rows and enforce holdout separation."""
    out = df[df["net_r"].notna()].copy()
    if out.empty:
        return out
    dates = _date_series(out)
    if dates.max() >= holdout_start:
        raise HoldoutAccessError(f"data reaches holdout ({holdout_start}); discovery refuses holdout rows")
    out["_day"] = dates
    out["_year"] = [d.year for d in dates]
    return out


def candidate_features(df: pd.DataFrame) -> list[str]:
    """Select causal feature columns: all `f_*` columns if present, else non-label predictors."""
    fcols = [c for c in df.columns if c.startswith("f_")]
    if fcols:
        return fcols
    return [c for c in df.columns if c not in NON_FEATURE_COLS and not c.startswith("_")]


def _candidate_rules(train: pd.DataFrame, cols: list[str], min_support: int) -> list[RuleSpec]:
    rules: list[RuleSpec] = []
    for c in cols:
        s = train[c]
        if pd.api.types.is_bool_dtype(s) or s.dtype == "boolean":
            for val in (True, False):
                if int((s == val).sum()) >= min_support:
                    rules.append(RuleSpec(c, "==", val))
        elif pd.api.types.is_numeric_dtype(s):
            vals = pd.to_numeric(s, errors="coerce").dropna().to_numpy(dtype=float)
            if len(vals) < min_support:
                continue
            qs = sorted({float(np.quantile(vals, q)) for q in DEFAULT_QUANTILES})
            for thr in qs:
                if int((vals >= thr).sum()) >= min_support:
                    rules.append(RuleSpec(c, ">=", thr))
                if int((vals <= thr).sum()) >= min_support:
                    rules.append(RuleSpec(c, "<=", thr))
        else:
            vc = s.dropna().astype(str).value_counts()
            if 2 <= len(vc) <= 8:
                for val, cnt in vc.items():
                    if cnt >= min_support:
                        rules.append(RuleSpec(c, "==", str(val)))
    return rules


def _score_mask(r: np.ndarray, mask: np.ndarray, min_support: int) -> float:
    sub = r[mask]
    n = len(sub)
    if n < min_support:
        return -math.inf
    std = float(sub.std(ddof=1)) if n > 1 else math.inf
    if std <= 1e-12:
        return -math.inf
    return float(sub.mean()) / (std / math.sqrt(n))


def walk_forward_rules(
    df: pd.DataFrame,
    holdout_start: date,
    *,
    first_test_year: int | None = None,
    embargo_days: int = 5,
    min_train: int = 80,
    allow_pairs: bool = True,
) -> DiscoveryReport:
    """In each test year, pick the highest t-stat single or paired rule on prior years only,
    then evaluate strictly out-of-sample on that test year."""
    data = prepare_table(df, holdout_start)
    rep = DiscoveryReport("walk_forward_rules")
    if data.empty:
        return rep
    cols = candidate_features(data)
    years = sorted(data["_year"].unique())
    default_start = years[1] if len(years) > 1 else years[0]
    start_year = first_test_year if first_test_year is not None else default_start
    kept_parts: list[pd.DataFrame] = []
    for y in [yr for yr in years if yr >= start_year]:
        cutoff = date(y, 1, 1) - timedelta(days=embargo_days)
        train = data[data["_day"] < cutoff]
        test = data[data["_year"] == y]
        if len(train) < min_train or test.empty:
            continue
        r_tr = train["net_r"].to_numpy(dtype=float)
        base_mean = float(test["net_r"].mean())
        singles = _candidate_rules(train, cols, min_train)
        scored: list[tuple[float, CompositeRule, np.ndarray]] = []
        for sp in singles:
            m = sp.mask(train)
            sc = _score_mask(r_tr, m, min_train)
            if math.isfinite(sc):
                scored.append((sc, CompositeRule((sp,)), m))
        if not scored:
            continue
        scored.sort(key=lambda x: x[0], reverse=True)
        best_sc, best_rule, _ = scored[0]
        if allow_pairs and len(scored) >= 2:
            top_singles = scored[:10]
            for i in range(len(top_singles)):
                for j in range(i + 1, len(top_singles)):
                    r1, m1 = top_singles[i][1].parts[0], top_singles[i][2]
                    r2, m2 = top_singles[j][1].parts[0], top_singles[j][2]
                    if r1.col == r2.col:
                        continue
                    m = m1 & m2
                    sc = _score_mask(r_tr, m, min_train)
                    if sc > best_sc:
                        best_sc, best_rule = sc, CompositeRule((r1, r2))
        tm = best_rule.mask(test)
        kept = test[tm]
        kept_parts.append(kept)
        rep.years.append(
            YearResult(
                y,
                best_rule.label(),
                len(test),
                base_mean,
                len(kept),
                float(kept["net_r"].mean()) if len(kept) else None,
                float((kept["net_r"] > 0).mean()) if len(kept) else None,
            )
        )
    rep.pooled_trades = pd.concat(kept_parts, ignore_index=True) if kept_parts else data.iloc[:0]
    return rep


def _design_matrix(
    train: pd.DataFrame, test: pd.DataFrame, cols: list[str]
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Build standardized numeric design matrices using training means/stds only (no leakage)."""
    used: list[str] = []
    tr_cols, te_cols = [], []
    for c in cols:
        s_tr = train[c]
        if pd.api.types.is_bool_dtype(s_tr) or s_tr.dtype == "boolean":
            x_tr = s_tr.astype("float64").to_numpy()
            x_te = test[c].astype("float64").to_numpy()
        elif pd.api.types.is_numeric_dtype(s_tr):
            x_tr = pd.to_numeric(s_tr, errors="coerce").to_numpy(dtype=float)
            x_te = pd.to_numeric(test[c], errors="coerce").to_numpy(dtype=float)
        else:
            continue
        ok = np.isfinite(x_tr)
        if ok.sum() < max(30, int(0.5 * len(train))):
            continue
        mu = float(np.mean(x_tr[ok]))
        sd = float(np.std(x_tr[ok]))
        if sd <= 1e-12:
            continue
        x_tr = np.where(np.isfinite(x_tr), (x_tr - mu) / sd, 0.0)
        x_te = np.where(np.isfinite(x_te), (x_te - mu) / sd, 0.0)
        tr_cols.append(np.clip(x_tr, -5.0, 5.0))
        te_cols.append(np.clip(x_te, -5.0, 5.0))
        used.append(c)
    if not used:
        return np.empty((len(train), 0)), np.empty((len(test), 0)), []
    return np.column_stack(tr_cols), np.column_stack(te_cols), used


def walk_forward_linear(
    df: pd.DataFrame,
    holdout_start: date,
    *,
    first_test_year: int | None = None,
    embargo_days: int = 5,
    min_train: int = 200,
    l2: float = 50.0,
    top_frac: float = 0.25,
) -> DiscoveryReport:
    """Walk-forward standardized Ridge regression predicting `net_r`. Selects the top `top_frac`
    of events by predicted score using a quantile cutoff computed on the training set only."""
    data = prepare_table(df, holdout_start)
    rep = DiscoveryReport("walk_forward_linear")
    if data.empty:
        return rep
    cols = candidate_features(data)
    years = sorted(data["_year"].unique())
    default_start = years[1] if len(years) > 1 else years[0]
    start_year = first_test_year if first_test_year is not None else default_start
    kept_parts: list[pd.DataFrame] = []
    last_weights: list[tuple[str, float]] = []
    for y in [yr for yr in years if yr >= start_year]:
        cutoff = date(y, 1, 1) - timedelta(days=embargo_days)
        train = data[data["_day"] < cutoff]
        test = data[data["_year"] == y]
        if len(train) < min_train or test.empty:
            continue
        x_tr, x_te, used = _design_matrix(train, test, cols)
        if not used:
            continue
        y_tr = train["net_r"].to_numpy(dtype=float)
        y_mu = float(y_tr.mean())
        yc = y_tr - y_mu
        gram = x_tr.T @ x_tr + l2 * np.eye(len(used))
        w = np.linalg.solve(gram, x_tr.T @ yc)
        pred_tr = y_mu + x_tr @ w
        pred_te = y_mu + x_te @ w
        thr = float(np.quantile(pred_tr, 1.0 - top_frac))
        kept = test[pred_te >= thr]
        kept_parts.append(kept)
        last_weights = sorted(
            [(c.removeprefix("f_"), float(wt)) for c, wt in zip(used, w, strict=True)],
            key=lambda item: abs(item[1]),
            reverse=True,
        )
        rep.years.append(
            YearResult(
                y,
                f"ridge_top_{int(top_frac * 100)}% (thr={thr:+.3f}R)",
                len(test),
                float(test["net_r"].mean()),
                len(kept),
                float(kept["net_r"].mean()) if len(kept) else None,
                float((kept["net_r"] > 0).mean()) if len(kept) else None,
            )
        )
    rep.pooled_trades = pd.concat(kept_parts, ignore_index=True) if kept_parts else data.iloc[:0]
    rep.top_weights = last_weights[:12]
    return rep


def exit_profile(df: pd.DataFrame) -> dict:
    """Measure gross/cost drag, target reach, traps, give-backs, and implied breakeven-1R lift."""
    d = df[df["net_r"].notna()]
    if d.empty:
        return {"n": 0}
    net = d["net_r"].to_numpy(dtype=float)
    out = {
        "n": len(d),
        "win_rate": float((net > 0).mean()),
        "net_r": float(net.mean()),
        "gross_r": float(d["gross_r"].mean()) if "gross_r" in d else math.nan,
        "cost_r": float(d["cost_r"].mean()) if "cost_r" in d else math.nan,
    }
    if "mfe_r" in d and d["mfe_r"].notna().any():
        mfe = d["mfe_r"].to_numpy(dtype=float)
        stop = (
            d["exit_reason"].astype(str).eq("STOP").to_numpy()
            if "exit_reason" in d
            else np.zeros(len(d), bool)
        )
        out["reach_0.5r"] = float((mfe >= 0.5).mean())
        out["reach_1.0r"] = float((mfe >= 1.0).mean())
        out["reach_1.5r"] = float((mfe >= 1.5).mean())
        out["reach_2.0r"] = float((mfe >= 2.0).mean())
        out["trap_rate"] = float((stop & (mfe < 0.5)).mean())
        out["giveback_rate"] = float((stop & (mfe >= 1.0)).mean())
        # Optimistic upper-bound diagnostic: if trades reaching +1R never closed below 0R
        be_capped = np.where((mfe >= 1.0) & (net < 0), 0.0, net)
        out["be1_floor_r"] = float(be_capped.mean())
    return out


def format_discovery(rep: DiscoveryReport) -> str:
    if not rep.years:
        return f"{rep.method}: insufficient data for walk-forward evaluation."
    lines = [
        f"## {rep.method}",
        "",
        "| test year | selected rule | base n | base R | kept n | kept R | kept win |",
        "|---|---|---|---|---|---|---|",
    ]
    for y in rep.years:
        kr = "-" if y.kept_mean_r is None else f"{y.kept_mean_r:+.3f}"
        kw = "-" if y.kept_win_rate is None else f"{y.kept_win_rate:.0%}"
        lines.append(
            f"| {y.year} | {y.rule} | {y.base_n} | {y.base_mean_r:+.3f} | {y.kept_n} | {kr} | {kw} |"
        )
    pos, tot = rep.positive_years
    beat, btot = rep.beat_base_years
    lines += [
        "",
        f"Pooled out-of-sample: {len(rep.pooled_trades)} trades, win rate {rep.win_rate:.1%}, "
        f"mean net R {rep.mean_r:+.3f}, positive years {pos}/{tot}, beat baseline {beat}/{btot}",
    ]
    if rep.top_weights:
        lines += ["", "Top standardized feature weights (latest fold):"]
        lines += [f"- `{name}`: {wt:+.4f}" for name, wt in rep.top_weights]
    return "\n".join(lines)
