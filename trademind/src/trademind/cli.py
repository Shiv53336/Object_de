"""TRADEMIND command line."""

from __future__ import annotations

import logging
import os
import shutil
import time
import webbrowser
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from datetime import time as dtime
from fractions import Fraction
from pathlib import Path
from typing import Annotated, NoReturn

import numpy as np
import pandas as pd
import typer
import yaml

from trademind import __version__
from trademind.database.journal import Journal, migrate, params_hash
from trademind.services.ai_research.review import daily_postmortem, make_llm, telegram_text, weekly_review
from trademind.services.backtesting.runner import check_split, run_backtest
from trademind.services.broker_gateway.kite import (
    InstrumentDirectory,
    KiteGateway,
    KiteSource,
    TokenStore,
    make_kite_client,
)
from trademind.services.events.build import build_events
from trademind.services.events.data import MARGIN_DAYS, chunk_done, download_plan, year_chunks
from trademind.services.events.store import quarters, read_events, read_meta, summary, write_chunk
from trademind.services.execution.kite_stream import KiteTickStream
from trademind.services.execution.live_paper import LivePaperRunner
from trademind.services.execution.paper_check import (
    OverlaySource,
    compare_bars,
    compare_trades,
    execution_drift,
    render,
    replay_day,
)
from trademind.services.fo.bhavcopy import fetch_day, fetch_raw, index_options
from trademind.services.fo.expiry import REF_LOT, SEBI_CHANGE, expiry_trades
from trademind.services.fo.expiry import TESTS as EXPIRY_TESTS
from trademind.services.fo.options import (
    OPTION_STRATEGIES,
    OptionBacktestConfig,
    format_options_report,
    run_options_backtest,
)
from trademind.services.fo.signals import (
    BUILDUP_DAYS,
    GAIN_OI,
    GAIN_RET,
    JUMP,
    PCR_MIN,
    PCR_WINDOW,
    long_buildup,
    oi_gainers,
    pcr_mood,
    per_symbol,
)
from trademind.services.instrument_registry.registry import build_instruments
from trademind.services.learning import arena
from trademind.services.learning.diagnose import diagnose, fmt, from_journal_trades, propose
from trademind.services.learning.discover import (
    exit_profile,
    format_discovery,
    walk_forward_linear,
    walk_forward_rules,
)
from trademind.services.learning.entry_audit import audit_daily_entries, audit_intraday_entries
from trademind.services.learning.ledger import (
    REAL_SOURCES,
    Hypothesis,
    LedgerError,
    ResearchLedger,
    config_universe_id,
    ledger_dir,
)
from trademind.services.learning.metrics import max_drawdown, scoreboard, to_markdown
from trademind.services.learning.pairs import (
    DEFAULT_SECTOR_PAIRS,
    PairConfig,
    format_pairs_report,
    run_pairs_backtest,
)
from trademind.services.learning.validation import (
    bootstrap_lower_bound,
    format_report,
    promotion_report,
    session_coverage,
)
from trademind.services.market_data.adjust import AdjustedSource, overnight_jumps
from trademind.services.market_data.source import DataSource, validate_bars
from trademind.services.market_data.store import CsvSource, ParquetStore
from trademind.services.market_data.synthetic import SyntheticSource
from trademind.services.momentum import TOP as MOM_TOP
from trademind.services.momentum import all_members as mom_all
from trademind.services.momentum import backtest as mom_backtest
from trademind.services.momentum import cagr as mom_cagr
from trademind.services.momentum import max_drawdown as mom_dd
from trademind.services.momentum import rebalance_rows
from trademind.services.momentum import top_n as mom_top_n
from trademind.services.notify.telegram import TOKEN_RE, Notifier
from trademind.services.ops import preflight as pf
from trademind.services.paper_broker.costs import compute_costs, slippage_fraction
from trademind.services.patterns.chart import chart_svg, page
from trademind.services.patterns.intraday import bars_15, symbol_events_15
from trademind.services.patterns.levels import levels_at
from trademind.services.patterns.paper import MIN_CLOSE_LOC as FP_MIN_CLOSE_LOC
from trademind.services.patterns.paper import MIN_STOP_PCT as FP_MIN_STOP_PCT
from trademind.services.patterns.paper import scan as fp_scan
from trademind.services.patterns.paper import summary as fp_summary
from trademind.services.patterns.select import MIN_VOTES, STRONG_TOUCHES, fixed_rule, rule_trend_strong, votes
from trademind.services.patterns.select import VERSION as SELECT_VERSION
from trademind.services.patterns.select import format_report as select_report
from trademind.services.patterns.select import gate as select_gate
from trademind.services.patterns.select import settings_hash as select_settings_hash
from trademind.services.patterns.select import walk_forward as walk_forward_words
from trademind.services.patterns.swings import ATR_MULT, atr, find_swings
from trademind.services.patterns.words import LENGTH as WORD_LENGTH
from trademind.services.patterns.words import SIZE_CUTS, simulate, symbol_events, word_summary, word_svg
from trademind.services.patterns.words import Rule as WordRule
from trademind.services.recording.recorder import Recorder
from trademind.services.recording.select import (
    INDICES,
    base_instruments,
    needs_recenter,
    option_instruments,
    strike_step,
)
from trademind.services.recording.stream import RawTickStream
from trademind.services.strategy_engine.events import build_detectors
from trademind.services.strategy_engine.registry import available, build_instances
from trademind.services.strategy_engine.swing import build_swing_instances
from trademind.services.strategy_engine.swing.base import available_swing
from trademind.services.swing.data import crosscheck, validate_daily
from trademind.services.swing.runner import run_swing_backtest
from trademind.services.swing.scanner import format_scan_report, scan_daily_opportunities
from trademind.services.swing.universe import load_universe, load_universe_named, size_problems
from trademind.shared.clock import IST, at
from trademind.shared.config import AppConfig, config_hash, load_config, runtime_paths
from trademind.shared.dotenv import load_env_file
from trademind.shared.enums import Segment
from trademind.shared.exceptions import TrademindError
from trademind.shared.logging import setup_logging
from trademind.shared.power import keep_awake, on_battery

log = logging.getLogger(__name__)
app = typer.Typer(no_args_is_help=True, add_completion=False, help="TRADEMIND (paper trading only)")
data_app = typer.Typer(no_args_is_help=True, help="Market data tools")
universe_app = typer.Typer(no_args_is_help=True, help="Swing universe membership (T21)")
paper_app = typer.Typer(no_args_is_help=True, help="Live paper trading (simulated fills only)")
db_app = typer.Typer(help="Journal database (T06)", no_args_is_help=True)
research_app = typer.Typer(no_args_is_help=True, help="AI research notes (advisory only)")
app.add_typer(data_app, name="data")
app.add_typer(universe_app, name="universe")
events_app = typer.Typer(no_args_is_help=True, help="Setup events, features and labels (T24)")
app.add_typer(events_app, name="events")
patterns_app = typer.Typer(no_args_is_help=True, help="Chart reading: swings and discovered patterns (T26)")
app.add_typer(patterns_app, name="patterns")
app.add_typer(paper_app, name="paper")
app.add_typer(db_app, name="db")
app.add_typer(research_app, name="research")

ConfigDir = Annotated[Path | None, typer.Option(help="Config directory (default: ./config)")]
Source = Annotated[str, typer.Option(help="synthetic | parquet | csv | kite")]


def _date(s: str) -> date:
    try:
        return date.fromisoformat(s)
    except ValueError as exc:
        raise typer.BadParameter(f"expected YYYY-MM-DD, got {s!r}") from exc


def _now() -> pd.Timestamp:
    return pd.Timestamp.now(tz=IST)


def _kite_env() -> tuple[str, str]:
    key, secret = os.environ.get("KITE_API_KEY", ""), os.environ.get("KITE_API_SECRET", "")
    if not key:
        typer.echo("error: set KITE_API_KEY (and KITE_API_SECRET) in .env", err=True)
        raise typer.Exit(2)
    return key, secret


def _request_token(text: str) -> str:
    m = TOKEN_RE.search(text.strip())
    if not m:
        typer.echo("error: no request_token found in what you pasted", err=True)
        raise typer.Exit(2)
    return m.group(1) or m.group(2)


def _kite(today: date) -> tuple[str, str, KiteGateway, InstrumentDirectory]:
    key, _ = _kite_env()
    token = TokenStore(runtime_paths().data_dir / "kite_token.json").load(today)
    if not token:
        typer.echo("error: no Kite session for today: run `trademind login`", err=True)
        raise typer.Exit(2)
    gateway = KiteGateway(make_kite_client(key, token))
    directory = InstrumentDirectory.load_or_fetch(gateway, runtime_paths().data_dir, today)
    return key, token, gateway, directory


def _kite_instruments(cfg: AppConfig, directory: InstrumentDirectory, today: date) -> dict:
    overrides = {}
    for sym, inst in build_instruments(cfg.settings).items():
        found = directory.lot_and_tick(sym, inst.kind, today)
        if found:
            overrides[sym] = found
    return build_instruments(cfg.settings, overrides)


def _source(cfg: AppConfig, name: str, seed: int, csv_root: Path | None) -> DataSource:
    s = cfg.settings
    if name == "synthetic":
        return SyntheticSource(seed, build_instruments(s), s.session, s.market_symbol)
    if name == "parquet":
        return AdjustedSource(ParquetStore(runtime_paths().bars_dir), cfg.corporate_actions)
    if name == "csv":
        if csv_root is None:
            raise typer.BadParameter("--csv-root is required for --source csv")
        return AdjustedSource(CsvSource(csv_root), cfg.corporate_actions)
    if name == "kite":
        today = _now().date()
        _, _, gateway, directory = _kite(today)
        return AdjustedSource(KiteSource(gateway, directory), cfg.corporate_actions)
    raise typer.BadParameter(f"unknown source {name!r}")


def _day_source(name: str, csv_root: Path | None) -> DataSource:
    """Daily bars for swing. Kite day candles are already adjusted, so no corporate actions (D34)."""
    if name == "parquet":
        return ParquetStore(runtime_paths().bars_dir)
    if name == "csv":
        if csv_root is None:
            raise typer.BadParameter("--csv-root is required for --source csv")
        return CsvSource(csv_root)
    if name == "kite":
        _, _, gateway, directory = _kite(_now().date())
        return KiteSource(gateway, directory)
    raise typer.BadParameter(f"swing needs real daily data: --source parquet, csv or kite (got {name!r})")


def _is_swing(only: set[str] | None) -> bool:
    """True if every selected instance runs on daily bars; refuses a mix (T18)."""
    if not only:
        return False
    day = {x for x in only if x.endswith("@day")}
    if day and day != only:
        typer.echo("error: daily (@day) and intraday instances cannot run in one backtest", err=True)
        raise typer.Exit(2)
    return bool(day)


@app.callback()
def _main(log_level: Annotated[str, typer.Option(help="Log level")] = "WARNING") -> None:
    load_env_file(Path(os.environ.get("TRADEMIND_ENV_FILE", ".env")))
    setup_logging(log_level, json_output=os.environ.get("TRADEMIND_LOG_JSON", "1") == "1")


@app.command()
def version() -> None:
    """Print the version."""
    typer.echo(__version__)


@app.command()
def strategies() -> None:
    """List implemented strategies and configured instances."""
    cfg = load_config()
    impl = set(available())
    typer.echo("implemented: " + ", ".join(sorted(impl)))
    for ic in cfg.strategies.instances:
        state = "enabled" if ic.enabled else "disabled"
        mark = "" if ic.id in impl else " (not implemented)"
        typer.echo(f"  {ic.instance_id:40s} {state}{mark}")
    swing_impl = set(available_swing())
    for sc in cfg.strategies.swing:
        state = "enabled" if sc.enabled else "disabled"
        mark = "" if sc.id in swing_impl else " (not implemented)"
        typer.echo(f"  {sc.instance_id:40s} {state}{mark}")


def _uncap_trade_limits(cfg: AppConfig) -> AppConfig:
    """Lift daily trade/open/streak caps in memory for unconstrained strategy testing."""
    r = cfg.settings.risk.model_copy(
        update={
            "max_trades_per_day": 10_000,
            "max_open_positions": 10_000,
            "max_consecutive_losses": 10_000,
            "daily_loss_limit_r": -10_000.0,
        }
    )
    sw = cfg.settings.swing
    if sw is not None:
        sw_risk = sw.risk.model_copy(
            update={
                "max_trades_per_day": 10_000,
                "max_open_positions": 10_000,
                "max_consecutive_losses": 0,
                "daily_loss_limit_r": None,
            }
        )
        sw = sw.model_copy(update={"risk": sw_risk})
    return replace(cfg, settings=cfg.settings.model_copy(update={"risk": r, "swing": sw}))


@app.command()
def backtest(
    start: Annotated[str, typer.Option(help="First session, YYYY-MM-DD")],
    end: Annotated[str, typer.Option(help="Last session, YYYY-MM-DD")],
    source: Source = "synthetic",
    seed: Annotated[int, typer.Option(help="Seed for synthetic data")] = 7,
    csv_root: Annotated[Path | None, typer.Option(help="Root folder for --source csv")] = None,
    instances: Annotated[str | None, typer.Option(help="Comma list, e.g. orb_momentum@5minute")] = None,
    by: Annotated[str | None, typer.Option(help="Break down by a context tag, or year | quarter")] = None,
    split: Annotated[str, typer.Option(help="research (before the holdout) | forward (after)")] = "research",
    no_trade_cap: Annotated[
        bool, typer.Option(help="Lift max trades/open/loss-limit caps for testing")
    ] = False,
    config_dir: ConfigDir = None,
) -> None:
    """Run a backtest and print the scoreboard. Holdout data is reachable only through `validate`."""
    if split not in ("research", "forward"):
        typer.echo("error: --split must be research or forward", err=True)
        raise typer.Exit(2)
    cfg = load_config(config_dir)
    if no_trade_cap:
        cfg = _uncap_trade_limits(cfg)
    only = {x.strip() for x in instances.split(",")} if instances else None
    journal = Journal(runtime_paths().database_url)

    def progress(day: date, k: int, n: int) -> None:
        if k % 20 == 0 or k == n:
            typer.echo(f"  {k}/{n} sessions ({day})", err=True)

    try:
        if _is_swing(only):
            run_id = run_swing_backtest(cfg, _day_source(source, csv_root), _date(start), _date(end), journal,
                                        data_split=split, only=only, source_name=source, progress=progress)
        else:
            run_id = run_backtest(
                cfg,
                _source(cfg, source, seed, csv_root),
                _date(start),
                _date(end),
                journal,
                data_split=split,
                only=only,
                source_name=source,
                progress=progress,
            )
    except TrademindError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"run_id: {run_id}")
    trades = journal.read_trades(run_id)
    typer.echo(to_markdown(scoreboard(trades, cfg.settings.analytics.min_trades, by)))


@app.command()
def validate(
    instance: Annotated[str, typer.Option(help="Strategy instance, e.g. orb_momentum@5minute")],
    source: Annotated[str, typer.Option(help="Real data only: parquet | csv | kite")],
    start: Annotated[str | None, typer.Option(help="First holdout session (default: window start)")] = None,
    end: Annotated[str | None, typer.Option(help="Last holdout session (default: window end)")] = None,
    csv_root: Annotated[Path | None, typer.Option(help="Root folder for --source csv")] = None,
    config_dir: ConfigDir = None,
) -> None:
    """Out-of-sample check and promotion gate (PLAN 9.3, DECISIONS D29). The only command that
    reads holdout data. Every check that can refuse runs before any holdout data is read."""
    cfg = load_config(config_dir)
    v = cfg.settings.validation
    window = v.window
    first, last = (_date(start) if start else window[0]), (_date(end) if end else window[1])

    def refuse(msg: str) -> NoReturn:
        typer.echo(f"error: {msg}", err=True)
        raise typer.Exit(2)

    if source not in REAL_SOURCES:
        refuse("the holdout needs real market data: pass --source parquet (or csv, kite)")
    if first < window[0] or last > window[1] or first > last:
        refuse(f"holdout sessions must lie within the fixed window {window[0]}..{window[1]}")
    swing = instance.endswith("@day")
    try:
        if swing:
            (strat,) = build_swing_instances(cfg.strategies.swing, {instance})
            universe_id = load_universe(cfg).id
        else:
            (strat,) = build_instances(cfg.strategies, {instance})
            universe_id = config_universe_id(cfg)
    except TrademindError as exc:
        refuse(str(exc))
    hyp = Hypothesis(strat.id, strat.version, strat.timeframe,
                     params_hash(strat.params.model_dump(mode="json")), universe_id)
    ledger = ResearchLedger(ledger_dir(cfg))
    try:
        if ledger.uncommitted():
            refuse(f"the research ledger ({ledger.root}) has uncommitted changes; commit it first "
                   "so no holdout look can be lost: git add ledger && git commit -m ledger")
        looks = ledger.looks(strat.id, window)
        research_trials = ledger.distinct_hypotheses()
    except LedgerError as exc:
        refuse(str(exc))
    if len(looks) >= v.max_holdout_evals:
        refuse(f"{strat.id} has used its {v.max_holdout_evals} holdout looks for {window[0]}..{window[1]} "
               "(every version, timeframe and parameter set counts). Judge it on forward paper data "
               "instead (docs/CHARTER.md).")

    journal = Journal(runtime_paths().database_url)
    research = journal.find_research_run(instance, strat.version, hyp.params_hash,
                                         config_hash(cfg.config_dir), REAL_SOURCES)
    if research is None:
        refuse(f"no finished research backtest on real data for {instance} v{strat.version} with the "
               "current config and parameters. Run it first, e.g. `trademind backtest --source parquet "
               f"--start 2025-05-01 --end {window[0] - timedelta(days=1)} --instances {instance}`")
    covered = session_coverage(research["n_sessions"], research["period_start"], research["period_end"])
    if covered < v.min_session_coverage:
        refuse(f"research run {research['run_id']} simulated only {covered:.0%} of the weekdays in its "
               f"period (need {v.min_session_coverage:.0%}); download the missing data and rerun it")

    if swing:
        data = _day_source(source, csv_root)
        market = cfg.settings.swing.regime_symbol
        bars = data.get_bars(market, cfg.settings.swing.interval, first, last)
    else:
        data = _source(cfg, source, 7, csv_root)
        market = cfg.settings.market_symbol
        bars = data.get_bars(market, cfg.settings.session.base_interval, first, last)
    days = sorted(set(bars["ts"].dt.date)) if not bars.empty else []
    if session_coverage(len(days), first, last) < v.min_session_coverage:
        refuse(f"only {len(days)} sessions of {market} data in {first}..{last}; download the holdout "
               "period first. No look was used.")

    try:
        runner = run_swing_backtest if swing else run_backtest
        holdout = runner(cfg, data, first, last, journal, data_split="holdout", only={instance},
                         source_name=source)
    except (TrademindError, ValueError) as exc:
        refuse(f"{exc}. No look was recorded.")
    report = promotion_report(journal, v, instance, strat.version, research["run_id"], holdout,
                              research_trials=research_trials, holdout_evals=len(looks) + 1)
    ledger.record_look(hyp, window=window, period=(first, last), research_run_id=research["run_id"],
                       holdout_run_id=holdout, passed=report["passed"], source=source)
    typer.echo(format_report(report))
    typer.echo(f"\nHoldout look {len(looks) + 1} of {v.max_holdout_evals} for {strat.id} recorded in "
               f"{ledger.root}. Commit it now: git add ledger && git commit -m 'holdout look'")


@app.command()
def report(
    run_id: Annotated[str, typer.Option(help="Run id from `backtest`")],
    by: Annotated[str | None, typer.Option(help="Context tag to break down by")] = None,
    config_dir: ConfigDir = None,
) -> None:
    """Scoreboard for a past run."""
    cfg = load_config(config_dir)
    journal = Journal(runtime_paths().database_url)
    if journal.get_run(run_id) is None:
        typer.echo(f"error: run {run_id} not found", err=True)
        raise typer.Exit(2)
    trades = journal.read_trades(run_id)
    typer.echo(to_markdown(scoreboard(trades, cfg.settings.analytics.min_trades, by)))


@app.command()
def runs(limit: int = 20) -> None:
    """List recent runs."""
    df = Journal(runtime_paths().database_url).read_runs(limit)
    if df.empty:
        typer.echo("no runs yet")
        return
    for _, r in df.iterrows():
        typer.echo(
            f"{r['run_id']}  {r['status']:7s} {r['data_split']:9s} "
            f"{r['period_start']}..{r['period_end']}  trades={r['n_trades']}"
        )


@app.command()
def login(
    telegram: Annotated[bool, typer.Option(help="Send the login link on Telegram, wait for reply")] = False,
    timeout: Annotated[int, typer.Option(help="Seconds to wait for the Telegram reply")] = 1800,
) -> None:
    """Daily Kite login: open the URL, log in, paste the request_token from the redirect URL."""
    key, secret = _kite_env()
    if not secret:
        typer.echo("error: set KITE_API_SECRET in .env", err=True)
        raise typer.Exit(2)
    store = TokenStore(runtime_paths().data_dir / "kite_token.json")
    if store.load(_now().date()):
        typer.echo("Already logged in for today.")
        return
    gateway = KiteGateway(make_kite_client(key))
    if telegram:
        notifier = Notifier()
        if not notifier.enabled:
            typer.echo("error: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID for --telegram", err=True)
            raise typer.Exit(2)
        request_token = notifier.wait_for_request_token(gateway.login_url(), timeout_s=timeout)
        if not request_token:
            typer.echo("error: no login received", err=True)
            raise typer.Exit(3)
    else:
        url = gateway.login_url()
        typer.echo(f"1. Log in at: {url}")
        typer.echo("2. Paste the whole address you land on (it contains request_token=...).")
        webbrowser.open(url)
        request_token = _request_token(typer.prompt("redirect URL or request_token"))
    access = gateway.create_session(request_token, secret)
    store.save(access, _now().date())
    user = KiteGateway(make_kite_client(key, access)).profile().get("user_name", "?")
    typer.echo(f"Logged in as {user}. Session valid for today only.")
    if telegram:
        Notifier().send(f"TRADEMIND: logged in as {user}. Paper trading starts at 09:15.")


@app.command()
def api(
    host: str = "127.0.0.1",
    port: int = 8000,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open dashboard in browser")] = False,
) -> None:
    """Serve the read-only live & historical trading dashboard API."""
    import uvicorn

    from trademind.api.main import create_app

    url = f"http://{host}:{port}/dashboard"
    typer.echo(f"TRADEMIND dashboard: {url}")
    if open_browser:
        webbrowser.open(url)
    uvicorn.run(create_app(), host=host, port=port)


@data_app.command("synth")
def data_synth(
    start: Annotated[str, typer.Option()],
    end: Annotated[str, typer.Option()],
    seed: int = 7,
    config_dir: ConfigDir = None,
) -> None:
    """Write synthetic base bars into data/bars_synthetic (never into the research store)."""
    cfg = load_config(config_dir)
    s = cfg.settings
    src = SyntheticSource(seed, build_instruments(s), s.session, s.market_symbol)
    store = ParquetStore(runtime_paths().synthetic_bars_dir)
    for sym in build_instruments(s):
        n = store.write(sym, s.session.base_interval, src.get_bars(sym, s.session.base_interval,
                                                                   _date(start), _date(end)))
        typer.echo(f"{sym}: {n} bars")


@data_app.command("download")
def data_download(
    start: Annotated[str, typer.Option(help="First date, YYYY-MM-DD")],
    end: Annotated[str, typer.Option(help="Last date, YYYY-MM-DD")],
    symbols: Annotated[str, typer.Option(help="Comma list, or 'all' for the universe")] = "all",
    interval: Annotated[str, typer.Option(help="1minute (intraday) | day (swing)")] = "1minute",
    replace: Annotated[bool, typer.Option(help="Replace the stored file instead of merging (day: after a "
                                          "new split, since Kite re-adjusts all history)")] = False,
    universe: Annotated[str | None, typer.Option(help="1minute only: a membership file under the config "
                                                 "directory, e.g. universe/nifty100.csv. Downloads every "
                                                 "member's stints from --start, plus indices (T24)")] = None,
    part: Annotated[str, typer.Option(help="With --universe: 'k/n' downloads every n-th symbol from the "
                                      "k-th, so n downloads can run side by side (n <= 6 keeps under "
                                      "Kite's 3 requests a second)")] = "1/1",
    config_dir: ConfigDir = None,
) -> None:
    """Download candles from Kite into the Parquet store (read-only API). `--interval day` downloads
    the swing universe plus the regime symbol."""
    cfg = load_config(config_dir)
    s = cfg.settings
    today = _now().date()
    _, _, gateway, directory = _kite(today)
    source = KiteSource(gateway, directory)
    store = ParquetStore(runtime_paths().bars_dir)
    if interval == "day":
        _download_day(cfg, source, store, symbols, _date(start), _date(end), replace)
        return
    if interval != s.session.base_interval:
        typer.echo(f"error: --interval must be {s.session.base_interval} or day", err=True)
        raise typer.Exit(2)
    if universe is not None:
        try:
            k, n = (int(x) for x in part.split("/"))
            assert 1 <= k <= n <= 6
        except (ValueError, AssertionError):
            typer.echo("error: --part must be k/n with 1 <= k <= n <= 6", err=True)
            raise typer.Exit(2) from None
        _download_universe_minutes(cfg, source, store, universe, _date(start), _date(end), k, n)
        return
    wanted = list(build_instruments(s)) if symbols == "all" else [x.strip() for x in symbols.split(",")]
    for sym in wanted:
        df = source.get_bars(sym, s.session.base_interval, _date(start), _date(end))
        total = store.write(sym, s.session.base_interval, df) if not df.empty else 0
        found = validate_bars(df, s.session, s.session.base_minutes)
        problems = "; ".join(p for p in found if not p.startswith("info"))
        typer.echo(f"{sym}: +{len(df)} bars (store {total}){'  PROBLEMS: ' + problems if problems else ''}")


@data_app.command("instruments")
def data_instruments(
    write_expiries: Annotated[bool, typer.Option(help="Write upcoming expiries to expiries.yaml")] = False,
    config_dir: ConfigDir = None,
) -> None:
    """Refresh the Kite instruments dump; compare lot sizes with config."""
    cfg = load_config(config_dir)
    today = _now().date()
    _, _, _, directory = _kite(today)
    for sym, inst in build_instruments(cfg.settings).items():
        found = directory.lot_and_tick(sym, inst.kind, today)
        note = "" if not found or found[0] == inst.lot_size else "  <- differs from config"
        typer.echo(f"{sym:12s} token={directory.token(sym)} kite={found} config_lot={inst.lot_size}{note}")
    if write_expiries:
        exp = directory.expiries(today)
        merged = {k: sorted({*cfg.expiries.get(k, []), *v}) for k, v in exp.items()}
        path = cfg.config_dir / "expiries.yaml"
        dump = yaml.safe_dump({k: [d.isoformat() for d in v] for k, v in merged.items()})
        path.write_text(dump, encoding="utf-8")
        typer.echo(f"wrote {path}")


@paper_app.command("run")
def paper_run(
    grace: Annotated[float, typer.Option(help="Seconds to wait after each minute before processing")] = 5.0,
    no_trade_cap: Annotated[
        bool, typer.Option(help="Lift max trades/open/loss-limit caps for testing")
    ] = False,
    config_dir: ConfigDir = None,
) -> None:
    """Live paper trading for today, from Kite ticks. Simulated fills only; no orders are sent."""
    cfg = load_config(config_dir)
    if no_trade_cap:
        cfg = _uncap_trade_limits(cfg)
    s = cfg.settings
    today = _now().date()
    key, token, gateway, directory = _kite(today)
    instruments = _kite_instruments(cfg, directory, today)
    paths = runtime_paths()
    store = AdjustedSource(ParquetStore(paths.bars_dir), cfg.corporate_actions)
    journal = Journal(paths.database_url)
    notifier = Notifier()
    candles = KiteSource(gateway, directory)

    def fetch_minutes(symbols: list[str], start: pd.Timestamp, now: pd.Timestamp) -> dict:
        return {sym: candles.get_bars(sym, s.session.base_interval, today, today) for sym in symbols}

    try:
        runner = LivePaperRunner(cfg, store, journal, build_instances(cfg.strategies), today,
                                 notifier=notifier, instruments=instruments, grace_seconds=grace,
                                 live_store=ParquetStore(paths.live_bars_dir),
                                 fetch_minutes=fetch_minutes,
                                 state_path=paths.data_dir / "live_state.json")
    except TrademindError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    syms = list(runner._today)
    now = _now()
    if now > at(today, s.session.open):
        bars = {sym: candles.get_bars(sym, s.session.base_interval, today, today) for sym in syms}
        n = runner.backfill(bars, now)
        typer.echo(f"backfilled {n} bars")
    stream = KiteTickStream(key, token, {directory.token(sym): sym for sym in syms}, runner.on_ticks, _now)
    stream.start()
    typer.echo(f"paper run {runner.run_id} started for {len(syms)} symbols; Ctrl+C to stop")
    if on_battery():
        typer.echo("warning: on battery power; plug the laptop in for the session", err=True)
    with keep_awake() as awake:
        if awake:
            typer.echo("Windows sleep is blocked until the run ends (the lid must stay open)")
        try:
            while not runner.finished:
                runner.poll(_now())
                time.sleep(1)
        except KeyboardInterrupt:
            typer.echo("stopping early: positions close at the last bar; the day will not count")
            runner.finish(status="stopped")
        except Exception as exc:
            notifier.error(f"paper run crashed: {type(exc).__name__}: {exc}. Restart `trademind paper run`; "
                           "it backfills the missed minutes.")
            try:
                runner.finish(status="crashed")
            except Exception:  # keep the original error
                log.exception("could not record the crashed run")
            raise
        finally:
            stream.stop()
    typer.echo(runner.summary(runner.result) if runner.result else "no result")


@app.command()
def preflight(
    purpose: Annotated[str, typer.Option("--for", help="paper | backtest")] = "paper",
    online: Annotated[bool, typer.Option(help="Also check the Kite session and clock online")] = True,
    config_dir: ConfigDir = None,
) -> None:
    """Readiness check for today: config, keys, Kite login, history, journal, disk, power, clock."""
    if purpose not in {"paper", "backtest"}:
        raise typer.BadParameter("--for must be paper or backtest")
    paths = runtime_paths()
    now = _now()
    checks = [pf.check_python()]
    try:
        cfg = load_config(config_dir)
    except Exception as exc:  # the config error message is the useful part
        checks.append(pf.Check("config", pf.FAIL, f"{type(exc).__name__}: {exc}"))
        text, code = pf.summarize(checks)
        typer.echo(text)
        raise typer.Exit(code) from exc
    checks.append(pf.check_config(cfg))
    checks += pf.check_env(os.environ, purpose)
    checks.append(pf.check_token(paths, now.date(), purpose))
    checks += pf.check_history(cfg, ParquetStore(paths.bars_dir), now.date(), purpose)
    checks.append(pf.check_journal(Journal(paths.database_url).ping))
    checks.append(pf.check_disk(paths.data_dir))
    if purpose == "paper":
        checks.append(pf.check_session_time(cfg, now))
        checks.append(pf.check_timezone(datetime.now().astimezone().utcoffset()))
        power = pf.check_power(on_battery())
        if power:
            checks.append(power)
    if online:
        checks += _online_checks(now)
    text, code = pf.summarize(checks)
    typer.echo(text)
    raise typer.Exit(code)


def _online_checks(now: pd.Timestamp) -> list[pf.Check]:
    import httpx

    out = []
    try:
        header = httpx.head("https://api.kite.trade", timeout=5).headers.get("date")
    except httpx.HTTPError:
        header = None
    out.append(pf.check_clock(header, _now()))
    key = os.environ.get("KITE_API_KEY", "")
    token = TokenStore(runtime_paths().data_dir / "kite_token.json").load(now.date())
    if key and token:
        try:
            user = KiteGateway(make_kite_client(key, token)).profile().get("user_name", "?")
            out.append(pf.Check("kite api", pf.OK, f"session works (user {user})"))
        except Exception as exc:  # any Kite error means today's session is unusable
            out.append(pf.Check("kite api", pf.FAIL, f"session rejected: {exc}; run `trademind login`"))
    return out


@paper_app.command("check")
def paper_check(
    day: Annotated[str | None, typer.Option(help="Paper day to check, YYYY-MM-DD (default: today)")] = None,
    kite: Annotated[bool, typer.Option(help="Fetch Kite candles to compare bars (needs a login)")] = True,
    config_dir: ConfigDir = None,
) -> None:
    """Compare a live paper day with backtest replays of the same day. Writes data/checks/DAY.md."""
    cfg = load_config(config_dir)
    s = cfg.settings
    d = _date(day) if day else _now().date()
    paths = runtime_paths()
    journal = Journal(paths.database_url)
    runs = journal.read_runs_between(d, d, "live")
    if runs.empty:
        typer.echo(f"error: no finished live paper run on {d}", err=True)
        raise typer.Exit(2)
    run = runs.iloc[-1]
    run_id, instance_ids = str(run["run_id"]), list(run["instances"] or [])
    live_trades = journal.read_trades(run_id)
    store = AdjustedSource(ParquetStore(paths.bars_dir), cfg.corporate_actions)
    live_store = ParquetStore(paths.live_bars_dir)
    notes: list[str] = []
    if run.get("notes"):
        notes.append(f"Stream health during the run: {run['notes']}")

    official: dict[str, pd.DataFrame] = {}
    instruments = None
    token = TokenStore(paths.data_dir / "kite_token.json").load(_now().date())
    if kite and token:
        _, _, gateway, directory = _kite(_now().date())
        instruments = _kite_instruments(cfg, directory, _now().date())
        src = KiteSource(gateway, directory)
        official = {sym: src.get_bars(sym, s.session.base_interval, d, d) for sym in build_instruments(s)}
    elif kite:
        notes.append("No Kite session today, so bars were not compared: run `trademind login` first.")
    if instruments is None:
        notes.append("Lot sizes come from config; if Kite's differ, quantities and P&L will differ too.")

    bar_diffs = []
    live_bars: dict[str, pd.DataFrame] = {}
    for sym, inst in (instruments or build_instruments(s)).items():
        live = live_store.read(sym, s.session.base_interval, d, d)
        if live.empty:
            continue
        live_bars[sym] = live
        if sym in official and not official[sym].empty:
            bar_diffs.append(compare_bars(sym, live, official[sym], inst.tick_size))
    if not live_bars:
        typer.echo(f"error: no live bars for {d} in {paths.live_bars_dir}", err=True)
        raise typer.Exit(2)

    try:
        on_live = compare_trades(live_trades, replay_day(cfg, OverlaySource(store, d, live_bars), d,
                                                         instance_ids, instruments))
        on_official = None
        if official:
            overlay = OverlaySource(store, d, {k: v for k, v in official.items() if not v.empty})
            on_official = compare_trades(live_trades, replay_day(cfg, overlay, d, instance_ids, instruments))
    except TrademindError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    drift = execution_drift(live_trades, journal.read_quotes(run_id))

    report = render(d, run_id, bar_diffs, on_live, on_official, notes, drift)
    (paths.data_dir / "checks").mkdir(parents=True, exist_ok=True)
    (paths.data_dir / "checks" / f"{d.isoformat()}.md").write_text(report, encoding="utf-8")
    typer.echo(report)
    typer.echo(f"saved: {paths.data_dir / 'checks' / (d.isoformat() + '.md')}")
    raise typer.Exit(0 if on_live.exact else 1)


@db_app.command("upgrade")
def db_upgrade() -> None:
    """Bring the journal schema to the latest revision (also done automatically on every start)."""
    from sqlalchemy import create_engine

    url = runtime_paths().database_url
    typer.echo(f"journal: {migrate(create_engine(url))}")


@research_app.command("postmortem")
def research_postmortem(
    run_id: Annotated[str | None, typer.Option(help="Run to review (default: latest live run)")] = None,
    config_dir: ConfigDir = None,
) -> None:
    """LLM review of one paper-trading day; writes data/reports and a Telegram summary."""
    cfg = load_config(config_dir)
    journal = Journal(runtime_paths().database_url)
    if run_id is None:
        runs = journal.read_runs(50)
        live = runs[(runs["data_split"] == "live") & (runs["status"] == "done")] if not runs.empty else runs
        if live.empty:
            typer.echo("error: no finished live paper run to review", err=True)
            raise typer.Exit(2)
        run_id = str(live.iloc[0]["run_id"])
    try:
        note = daily_postmortem(cfg, journal, make_llm(cfg, journal), run_id,
                                runtime_paths().data_dir / "reports")
    except (TrademindError, ValueError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    text = telegram_text("TRADEMIND post-mortem", note)
    Notifier().send(text)
    typer.echo(text)


@research_app.command("weekly")
def research_weekly(
    start: Annotated[str | None, typer.Option(help="First day (default: 7 days ago)")] = None,
    end: Annotated[str | None, typer.Option(help="Last day (default: today)")] = None,
    config_dir: ConfigDir = None,
) -> None:
    """LLM review of the week; at most two proposals, written to data/research. Never applied."""
    cfg = load_config(config_dir)
    journal = Journal(runtime_paths().database_url)
    today = _now().date()
    a = _date(start) if start else today - pd.Timedelta(days=7).to_pytimedelta()
    b = _date(end) if end else today
    try:
        out = runtime_paths().data_dir / "research"
        note = weekly_review(cfg, journal, make_llm(cfg, journal), a, b, out)
    except (TrademindError, ValueError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    text = telegram_text("TRADEMIND weekly review", note)
    Notifier().send(text)
    typer.echo(text)


@data_app.command("validate")
def data_validate(
    symbol: Annotated[str, typer.Option(help="Symbol, or 'all' for the universe")],
    start: Annotated[str, typer.Option()],
    end: Annotated[str, typer.Option()],
    source: Source = "parquet",
    seed: int = 7,
    csv_root: Annotated[Path | None, typer.Option()] = None,
    interval: Annotated[str, typer.Option(help="1minute | day")] = "1minute",
    config_dir: ConfigDir = None,
) -> None:
    """Check stored bars against the bar contract. `--symbol all` checks the whole universe."""
    cfg = load_config(config_dir)
    s = cfg.settings
    if interval == "day":
        _validate_day(cfg, symbol, _date(start), _date(end), source, csv_root)
        return
    src = _source(cfg, source, seed, csv_root)
    symbols = list(build_instruments(s)) if symbol == "all" else [symbol]
    failed = []
    for sym in symbols:
        df = src.get_bars(sym, s.session.base_interval, _date(start), _date(end))
        problems = validate_bars(df, s.session, s.session.base_minutes)
        if sym not in {i.symbol for i in s.universe.indices}:
            problems += [f"possible split or bonus on {d}: open / previous close = {r:.2f}. If it is one, "
                         "add it to config/corporate_actions.yaml" for d, r in overnight_jumps(df)]
        typer.echo(f"{sym}: {len(df)} bars")
        typer.echo("  " + "\n  ".join(problems) if problems else "  OK")
        if df.empty or any(not p.startswith("info:") for p in problems):
            failed.append(sym)
    if len(symbols) > 1:
        typer.echo(f"\n{len(symbols) - len(failed)} of {len(symbols)} symbols clean"
                   + (f"; check: {', '.join(failed)}" if failed else ""))
    if failed:
        raise typer.Exit(1)


def _swing_or_exit(cfg: AppConfig):
    if cfg.settings.swing is None:
        typer.echo("error: settings.yaml has no swing block", err=True)
        raise typer.Exit(2)
    return cfg.settings.swing


def _download_universe_minutes(cfg: AppConfig, source: KiteSource, store: ParquetStore, name: str,
                               since: date, end: date, k: int = 1, n_parts: int = 1) -> None:
    """T24 history: each member's stints from `since`, a calendar year per request batch, skipping
    years already stored, so a stopped download resumes where it stopped."""
    s = cfg.settings
    interval = s.session.base_interval
    try:
        u = load_universe_named(cfg, name)
    except TrademindError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    plan = download_plan(u, since, end)
    for ic in s.universe.indices:
        plan[ic.symbol] = (since - timedelta(days=MARGIN_DAYS), end)
    plan = {sym: span for i, (sym, span) in enumerate(plan.items()) if i % n_parts == k - 1}
    typer.echo(f"universe {u.id}: {len(plan)} symbols in part {k}/{n_parts}")
    for n, (sym, (first, last)) in enumerate(plan.items(), start=1):
        stored = store.sessions(sym, interval)
        added = 0
        for a, b in year_chunks(first, last):
            if chunk_done(stored, a, b):
                continue
            try:
                df = source.get_bars(sym, interval, a, b)
            except KeyError:
                typer.echo(f"[{n}/{len(plan)}] {sym}: not in Kite's instrument list")
                break
            if not df.empty:
                store.write(sym, interval, df)
                added += len(df)
        typer.echo(f"[{n}/{len(plan)}] {sym} {first}..{last}: +{added} bars")


def _download_day(cfg: AppConfig, source: KiteSource, store: ParquetStore, symbols: str, start: date,
                  end: date, replace: bool) -> None:
    sw = _swing_or_exit(cfg)
    everyone = sorted({*load_universe(cfg).data_symbols(), sw.regime_symbol})
    wanted = everyone if symbols == "all" else [x.strip() for x in symbols.split(",")]
    for sym in wanted:
        try:
            df = source.get_bars(sym, "day", start, end)
        except KeyError:
            typer.echo(f"{sym}: not in Kite's instrument list (merged, delisted or renamed?)")
            continue
        if replace and store.path(sym, "day").exists():
            store.path(sym, "day").unlink()
        total = store.write(sym, "day", df) if not df.empty else 0
        problems = [p for p in validate_daily(df) if not p.startswith("info")]
        typer.echo(f"{sym}: +{len(df)} days (store {total})"
                   + (f"  PROBLEMS: {'; '.join(problems)}" if problems else ""))


def _validate_day(cfg: AppConfig, symbol: str, start: date, end: date, source: str,
                  csv_root: Path | None) -> None:
    sw = _swing_or_exit(cfg)
    src = _day_source(source, csv_root)
    regime = src.get_bars(sw.regime_symbol, "day", start, end)
    sessions = sorted(set(regime["ts"].dt.tz_convert(IST).dt.date)) if not regime.empty else []
    symbols = sorted({*load_universe(cfg).data_symbols(), sw.regime_symbol}) if symbol == "all" else [symbol]
    failed = []
    for sym in symbols:
        df = src.get_bars(sym, "day", start, end)
        problems = validate_daily(df, sessions)
        typer.echo(f"{sym}: {len(df)} days")
        typer.echo("  " + "\n  ".join(problems) if problems else "  OK")
        if df.empty or any(not p.startswith("info:") for p in problems):
            failed.append(sym)
    if len(symbols) > 1:
        typer.echo(f"\n{len(symbols) - len(failed)} of {len(symbols)} symbols clean"
                   + (f"; check: {', '.join(failed)}" if failed else ""))
    if failed:
        raise typer.Exit(1)


@data_app.command("fo-download")
def data_fo_download(
    start: Annotated[str, typer.Option(help="First date, YYYY-MM-DD")] = "2016-01-01",
    end: Annotated[str, typer.Option(help="Last date, YYYY-MM-DD")] = "2026-11-30",
    workers: Annotated[int, typer.Option(help="Files fetched at a time (be polite to NSE: 1-3)")] = 2,
) -> None:
    """T29: NSE F&O bhavcopy for every session (from the stored NIFTY 50 day candles), condensed to
    one row per underlying per day in data/fo/daily.parquet. Resumes; the raw files are not kept."""
    import httpx

    root = runtime_paths().data_dir / "fo"
    root.mkdir(parents=True, exist_ok=True)
    out = root / "daily.parquet"
    have = pd.read_parquet(out) if out.exists() else pd.DataFrame()
    done = set(pd.to_datetime(have["date"]).dt.date) if len(have) else set()
    missing_file = root / "missing.txt"
    missing = set(missing_file.read_text(encoding="utf-8").split()) if missing_file.exists() else set()
    store = ParquetStore(runtime_paths().bars_dir)
    days = [d for d in store.sessions("NIFTY 50", "day") if _date(start) <= d <= _date(end)
            and d not in done and d.isoformat() not in missing]
    typer.echo(f"{len(done)} days stored, {len(days)} to fetch")
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/120.0 Safari/537.36", "Accept": "*/*"}
    parts = [have] if len(have) else []
    from concurrent.futures import ThreadPoolExecutor

    def save() -> None:
        df = pd.concat(parts, ignore_index=True).sort_values(["date", "symbol"]).reset_index(drop=True)
        tmp = out.with_name(out.name + ".tmp")
        df.to_parquet(tmp, index=False)
        os.replace(tmp, out)
        missing_file.write_text("\n".join(sorted(missing)), encoding="utf-8", newline="\n")

    pool_size = max(1, min(workers, 3))
    with httpx.Client(headers=headers, timeout=60, follow_redirects=True) as client, \
            ThreadPoolExecutor(max_workers=pool_size) as pool:
        for k in range(0, len(days), 50):
            batch = days[k:k + 50]
            for d, res in zip(batch, pool.map(lambda d: fetch_day(client, d), batch), strict=True):
                if res is None:
                    missing.add(d.isoformat())
                else:
                    parts.append(res)
            save()
            typer.echo(f"{batch[-1]}: {min(k + 50, len(days))}/{len(days)} fetched, "
                       f"{len(missing)} without a file")
    typer.echo(f"wrote {out.resolve()}")


@data_app.command("fo-options")
def data_fo_options(
    start: Annotated[str, typer.Option(help="First date, YYYY-MM-DD")] = "2016-01-01",
    end: Annotated[str, typer.Option(help="Last date, YYYY-MM-DD")] = "2026-11-30",
    workers: Annotated[int, typer.Option(help="Files fetched at a time (be polite to NSE: 1-3)")] = 2,
) -> None:
    """Expiry-day tests (D49): NIFTY and BANKNIFTY options of the two nearest expiries within 10% of
    the future, with daily open, high, low and close, into data/fo/index_options.parquet. Resumes."""
    import httpx

    root = runtime_paths().data_dir / "fo"
    root.mkdir(parents=True, exist_ok=True)
    out = root / "index_options.parquet"
    have = pd.read_parquet(out) if out.exists() else pd.DataFrame()
    done = set(pd.to_datetime(have["date"]).dt.date) if len(have) else set()
    missing_file = root / "missing_options.txt"
    missing = set(missing_file.read_text(encoding="utf-8").split()) if missing_file.exists() else set()
    store = ParquetStore(runtime_paths().bars_dir)
    days = [d for d in store.sessions("NIFTY 50", "day") if _date(start) <= d <= _date(end)
            and d not in done and d.isoformat() not in missing]
    typer.echo(f"{len(done)} days stored, {len(days)} to fetch")
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/120.0 Safari/537.36", "Accept": "*/*"}
    parts = [have] if len(have) else []
    from concurrent.futures import ThreadPoolExecutor

    def one(client, d: date) -> pd.DataFrame | None:  # type: ignore[no-untyped-def]
        raw = fetch_raw(client, d)
        return None if raw is None else index_options(raw, d)

    def save() -> None:
        df = pd.concat(parts, ignore_index=True).sort_values(["date", "symbol", "expiry", "strike", "opt"])
        tmp = out.with_name(out.name + ".tmp")
        df.reset_index(drop=True).to_parquet(tmp, index=False)
        os.replace(tmp, out)
        missing_file.write_text("\n".join(sorted(missing)), encoding="utf-8", newline="\n")

    pool_size = max(1, min(workers, 3))
    with httpx.Client(headers=headers, timeout=60, follow_redirects=True) as client, \
            ThreadPoolExecutor(max_workers=pool_size) as pool:
        for k in range(0, len(days), 50):
            batch = days[k:k + 50]
            for d, res in zip(batch, pool.map(lambda d: one(client, d), batch), strict=True):
                if res is None:
                    missing.add(d.isoformat())
                elif len(res):
                    parts.append(res)
            save()
            typer.echo(f"{batch[-1]}: {min(k + 50, len(days))}/{len(days)} fetched, "
                       f"{len(missing)} without a file")
    typer.echo(f"wrote {out.resolve()}")


@data_app.command("crosscheck")
def data_crosscheck(
    start: Annotated[str, typer.Option()],
    end: Annotated[str, typer.Option()],
    symbol: Annotated[str, typer.Option(help="Symbol, or 'all' for the configured symbols")] = "all",
    config_dir: ConfigDir = None,
) -> None:
    """Kite day candles against days built from stored 1-minute candles (T18): open, high and low
    within a tick, volume within 1%. The close is only reported (the official close is an average)."""
    cfg = load_config(config_dir)
    store = ParquetStore(runtime_paths().bars_dir)
    symbols = list(build_instruments(cfg.settings)) if symbol == "all" else [symbol]
    failed = []
    for sym in symbols:
        day = store.read(sym, "day", _date(start), _date(end))
        minutes = store.read(sym, cfg.settings.session.base_interval, _date(start), _date(end))
        if day.empty or minutes.empty:
            typer.echo(f"{sym}: skipped (needs both day and minute data)")
            continue
        problems = crosscheck(day, minutes)
        hard = [p for p in problems if not p.startswith("info:")]
        typer.echo(f"{sym}: {'OK' if not hard else f'{len(hard)} days differ'}")
        shown = problems[:5] + ([f"... {len(problems) - 5} more"] if len(problems) > 5 else [])
        for p in shown:
            typer.echo(f"  {p}")
        if hard:
            failed.append(sym)
    if failed:
        raise typer.Exit(1)


@universe_app.command("check")
def universe_check(
    start: Annotated[str, typer.Option(help="First date, YYYY-MM-DD")],
    end: Annotated[str, typer.Option(help="Last date, YYYY-MM-DD")],
    expected: Annotated[int, typer.Option(help="Members expected on each day")] = 100,
    tolerance: Annotated[int, typer.Option(help="Allowed difference near a change")] = 2,
    grace: Annotated[int, typer.Option(help="Sessions around a change where the tolerance applies")] = 5,
    config_dir: ConfigDir = None,
) -> None:
    """Membership file checks (T21): member count per day, and the share of member-days with no
    daily data, by year (the survivorship gap; D35 accepts it below 10%)."""
    cfg = load_config(config_dir)
    sw = _swing_or_exit(cfg)
    try:
        u = load_universe(cfg)
    except TrademindError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    store = ParquetStore(runtime_paths().bars_dir)
    regime = store.read(sw.regime_symbol, "day", _date(start), _date(end))
    if regime.empty:
        typer.echo(f"error: no daily data for {sw.regime_symbol}; run `trademind data download "
                   "--interval day` first", err=True)
        raise typer.Exit(2)
    days = sorted(set(regime["ts"].dt.tz_convert(IST).dt.date))
    typer.echo(f"universe {u.id}: {len(u.stints)} stints, {len(u.data_symbols())} symbols with a Kite symbol")
    problems = size_problems(u, days, expected, tolerance, grace)
    typer.echo(f"member count: {'OK' if not problems else f'{len(problems)} days off'}")
    for p in problems[:10]:
        typer.echo(f"  {p}")
    have = {sym: set(store.sessions(sym, "day")) for sym in u.data_symbols()}
    by_year: dict[int, list[int]] = {}
    for d in days:
        row = by_year.setdefault(d.year, [0, 0])
        for st in u.stints:
            if st.covers(d):
                row[0] += 1
                row[1] += int(st.kite_symbol is None or d not in have.get(st.kite_symbol, set()))
    total = sum(r[0] for r in by_year.values())
    missing = sum(r[1] for r in by_year.values())
    typer.echo("\n| year | member-days | without data | share |\n|---|---|---|---|")
    for y, (n, m) in sorted(by_year.items()):
        typer.echo(f"| {y} | {n} | {m} | {m / n:.1%} |")
    share = missing / total if total else 1.0
    typer.echo(f"\nwithout data overall: {share:.1%} (D35: accepted below 10%; above it, add NSE bhavcopy)")
    if problems or share >= 0.10:
        raise typer.Exit(1)


@events_app.command("build")
def events_build(
    start: Annotated[str, typer.Option(help="First date, YYYY-MM-DD")] = "2016-01-01",
    end: Annotated[str, typer.Option(help="Last date, YYYY-MM-DD (before the holdout)")] = "2026-04-30",
    universe: Annotated[str, typer.Option(help="Membership file under the config directory")]
    = "universe/nifty100.csv",
    detectors: Annotated[str, typer.Option(help="Comma list, or 'all' (STRATEGIES Part F)")] = "all",
    rebuild: Annotated[bool, typer.Option(help="Rebuild quarters already built")] = False,
    config_dir: ConfigDir = None,
) -> None:
    """Build the event table one calendar quarter at a time from stored candles. Resumes: a quarter
    already built with the same universe, detectors and config is skipped. Writes no ledger lines."""
    cfg = load_config(config_dir)
    try:
        u = load_universe_named(cfg, universe)
        dets = build_detectors(None if detectors == "all" else [x.strip() for x in detectors.split(",")])
        check_split(cfg, _date(start), _date(end), "research")
    except TrademindError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    store = ParquetStore(runtime_paths().bars_dir)
    root = runtime_paths().data_dir / "events"
    want = {"universe_id": u.id, "detectors": sorted(f"{d.instance_id}:v{d.version}" for d in dets),
            "config_hash": config_hash(cfg.config_dir)}
    for name, a, b in quarters(_date(start), _date(end)):
        meta = read_meta(root, name)
        if meta and not rebuild and all(meta.get(k) == v for k, v in want.items()):
            typer.echo(f"{name}: built ({meta['events']} events), skipped")
            continue
        t0 = time.monotonic()
        with keep_awake():
            df, rep = build_events(cfg, store, u, a, b, dets, day_source=store)
        gap = rep.member_days_without_data / rep.member_days if rep.member_days else 0.0
        write_chunk(root, name, df, {**want, "start": a, "end": b, "events": len(df),
                                     "sessions": rep.sessions, "symbols": rep.symbols,
                                     "member_days": rep.member_days,
                                     "member_days_without_data": rep.member_days_without_data,
                                     "no_day_data": rep.no_day_data, "no_minute_data": rep.no_minute_data})
        typer.echo(f"{name}: {len(df)} events, {rep.sessions} sessions, {rep.symbols} stocks, "
                   f"{gap:.1%} member-days without data, {time.monotonic() - t0:.0f}s"
                   + (f"; no day candles: {', '.join(rep.no_day_data)}" if rep.no_day_data else ""))


@events_app.command("summary")
def events_summary() -> None:
    """Events, labelled share, win rate and mean R per detector, timeframe and year (T24 Output)."""
    typer.echo(summary(read_events(runtime_paths().data_dir / "events")))


@patterns_app.command("chart")
def patterns_chart(
    symbols: Annotated[str, typer.Option(help="Comma list of symbols with stored day candles")],
    start: Annotated[str, typer.Option(help="First date shown, YYYY-MM-DD")],
    end: Annotated[str, typer.Option(help="Last date shown, YYYY-MM-DD")],
    atr_mult: Annotated[float, typer.Option(help="A swing needs a reversal of this many ATRs")] = ATR_MULT,
    out: Annotated[Path | None, typer.Option(help="HTML file to write (default data/charts/swings.html)")]
    = None,
    lines: Annotated[bool, typer.Option(help="Draw the support and resistance levels known at the last day")]
    = True,
) -> None:
    """Daily candlestick charts with the swing points the harness finds, for checking by eye."""
    store = ParquetStore(runtime_paths().bars_dir)
    a, b = _date(start), _date(end)
    charts = []
    for sym in [x.strip() for x in symbols.split(",") if x.strip()]:
        df = store.read(sym, "day", a - timedelta(days=60), b).reset_index(drop=True)
        if df.empty:
            typer.echo(f"{sym}: no day candles stored", err=True)
            continue
        h, lo, c = (df[k].to_numpy(dtype=float) for k in ("high", "low", "close"))
        first = int((df["ts"].dt.tz_convert(IST).dt.date < a).sum())
        all_piv = find_swings(h, lo, c, atr_mult)
        piv = [replace(p, i=p.i - first, confirmed=p.confirmed - first) for p in all_piv if p.i >= first]
        lv = [replace(x, touches=tuple(k - first for k in x.touches))
              for x in levels_at(all_piv, atr(h, lo, c), len(df) - 1)] if lines else []
        charts.append(chart_svg(df.iloc[first:].reset_index(drop=True), piv,
                                f"{sym}  {a}..{b}  ({len(piv)} swings, {len(lv)} levels at the end)", lv))
    if not charts:
        raise typer.Exit(1)
    path = out or runtime_paths().data_dir / "charts" / "swings.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    note = ("Red dots: swing highs (HH higher high, LH lower high). Green dots: swing lows (HL higher low, "
            "LL lower low). Blue line: the zigzag through them. Dashed lines: support and resistance levels "
            "known at the last day (grey: 2 touches, gold: 3 or more), drawn from swing points of the last "
            "250 sessions within half an ATR of each other. Each swing is confirmed only after price has "
            "reversed by the threshold, so the harness never uses a turn before it was visible.")
    path.write_text(page("Swing points and levels (T26)", charts, note), encoding="utf-8")
    typer.echo(f"wrote {path.resolve()}")


@patterns_app.command("count")
def patterns_count(
    start: Annotated[str, typer.Option(help="First confirmation date, YYYY-MM-DD")] = "2010-01-01",
    end: Annotated[str, typer.Option(help="Last date (before the holdout)")] = "2026-04-30",
    universe: Annotated[str, typer.Option(help="Membership file under the config directory")]
    = "universe/nifty100.csv",
    length: Annotated[int, typer.Option(help="Swings per word")] = WORD_LENGTH,
    min_count: Annotated[int, typer.Option(help="Show words seen at least this often")] = 200,
    timeframe: Annotated[str, typer.Option(help="day (D40) | 15minute: intraday trade, D44")] = "day",
    config_dir: ConfigDir = None,
) -> None:
    """Step 2 (T26): every pattern word on daily charts of index members, with the fixed measuring
    trade after costs (D40). Descriptive only: picking patterns is step 3, on unseen years."""
    cfg = load_config(config_dir)
    try:
        check_split(cfg, _date(start), _date(end), "research")
        u = load_universe_named(cfg, universe)
    except (TrademindError, ValueError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    store = ParquetStore(runtime_paths().bars_dir)
    a, b = _date(start), _date(end)
    rows: list[dict] = []
    stints: dict[str, list] = {}
    for st in u.stints:
        if st.kite_symbol:
            stints.setdefault(st.kite_symbol, []).append(st)
    for sym, ss in sorted(stints.items()):
        if timeframe == "15minute":
            d = bars_15(store.read(sym, cfg.settings.session.base_interval, date(2016, 1, 1), b), cfg)
            found = symbol_events_15(d, sym, cfg, length) if len(d) else []
        else:
            d = store.read(sym, "day", date(2009, 1, 1), b)
            found = symbol_events(d, sym, cfg, length) if len(d) else []
        for ev in found:
            if a <= ev["confirmed"] <= b and any(st.covers(ev["confirmed"]) for st in ss):
                rows.append(ev)
    ev = pd.DataFrame(rows)
    if ev.empty:
        typer.echo("no events: download day candles first")
        raise typer.Exit(1)
    out_dir = runtime_paths().data_dir / "patterns"
    out_dir.mkdir(parents=True, exist_ok=True)
    suffix = "" if timeframe == "day" else f"_{timeframe}"
    ev.to_parquet(out_dir / f"words_{length}{suffix}.parquet", index=False)
    summ = word_summary(ev)
    top = summ[summ["n"] >= min_count]
    base = ev.groupby("side")["net_r"].agg(["count", "mean"])
    typer.echo(f"{len(ev)} occurrences, {summ['word'].nunique()} distinct words, {ev['symbol'].nunique()} "
               f"stocks, {a}..{b}")
    for side, r in base.iterrows():
        typer.echo(f"all {side}: {int(r['count'])} trades, mean net R {r['mean']:+.3f}")
    typer.echo(f"\n{len(top)} word/side pairs seen at least {min_count} times:\n")
    typer.echo(top.to_string(index=False, float_format=lambda x: f"{x:+.3f}"))
    html_rows = "".join(
        f"<tr><td>{word_svg(r.word, r.side)}</td><td><code>{r.word}</code></td><td>{r.side}</td>"
        f"<td>{r.n}</td><td>{r.stocks}</td><td>{r.win_rate:.1%}</td><td>{r.net_r:+.3f}</td>"
        f"<td>{r.positive_years}</td><td>{r.net_r_from_2016:+.3f}</td></tr>"
        for r in top.itertuples())
    table = ("<table><tr><th>shape</th><th>word</th><th>side</th><th>times</th><th>stocks</th>"
             "<th>win rate</th><th>mean net R</th><th>positive years</th><th>net R from 2016</th></tr>"
             f"{html_rows}</table>")
    note = (f"Daily charts, Nifty 100 members on each day, {a}..{b}. Each word is the last {length} swings "
            "(HH/LH/HL/LL and size: 1 small, 2 medium, 3 large, in ATR). Measured by one fixed trade: next "
            "open, stop at the last swing, 2R target, 20 days, delivery costs. Descriptive only: nothing "
            "here is picked yet.")
    path = runtime_paths().data_dir / "charts" / f"words_{length}{suffix}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page("Pattern words (T26 step 2)", [table], note), encoding="utf-8")
    typer.echo(f"\nwrote {path.resolve()}")


def _market_above_sma(cfg: AppConfig, days: pd.Series, n: int) -> np.ndarray:
    """For each date: did the market symbol close above its n-session average that day (from stored
    day candles; the last session on or before the date)."""
    store = ParquetStore(runtime_paths().bars_dir)
    m = store.read(cfg.settings.market_symbol, "day", date(2000, 1, 1), max(pd.to_datetime(days)).date())
    if m.empty:
        typer.echo(f"error: no day candles for {cfg.settings.market_symbol}", err=True)
        raise typer.Exit(2)
    close = m["close"].astype(float).to_numpy()
    sma = pd.Series(close).rolling(n, min_periods=n).mean().to_numpy()
    m_days = m["ts"].dt.tz_convert(IST).dt.date.to_numpy()
    idx = np.searchsorted(m_days, pd.to_datetime(days).dt.date.to_numpy(), side="right") - 1
    ok = idx >= 0
    up = np.zeros(len(days), dtype=bool)
    up[ok] = close[idx[ok]] > sma[idx[ok]]
    return up


def _stocks_above_sma(occ: pd.DataFrame, n: int) -> np.ndarray:
    """For each occurrence: did its stock close above its own n-session average on the confirmation
    day (stored day candles)."""
    store = ParquetStore(runtime_paths().bars_dir)
    up = np.zeros(len(occ), dtype=bool)
    conf = pd.to_datetime(occ["confirmed"]).dt.date.to_numpy()
    for sym, rows in occ.groupby("symbol").indices.items():
        d = store.read(str(sym), "day", date(2009, 1, 1), max(conf[rows]))
        if d.empty:
            continue
        close = d["close"].astype(float).to_numpy()
        sma = pd.Series(close).rolling(n, min_periods=n).mean().to_numpy()
        days = d["ts"].dt.tz_convert(IST).dt.date.to_numpy()
        idx = np.searchsorted(days, conf[rows], side="right") - 1
        ok = idx >= 0
        up[rows[ok]] = close[idx[ok]] > sma[idx[ok]]
    return up


def _fo_table() -> pd.DataFrame:
    path = runtime_paths().data_dir / "fo" / "daily.parquet"
    if not path.exists():
        typer.echo("error: run `trademind data fo-download` first", err=True)
        raise typer.Exit(2)
    return pd.read_parquet(path)


def _oi_keep(occ: pd.DataFrame, context: str) -> pd.Series:
    """D46 tests A and B: which occurrences the open-interest rule keeps (missing data: not kept)."""
    fo = _fo_table()
    conf = pd.to_datetime(occ["confirmed"]).dt.date
    if context == "oi_buildup":
        lb = long_buildup(per_symbol(fo))
        key = pd.MultiIndex.from_arrays([lb["symbol"], lb["date"]])
        found = pd.Series(lb["buildup"].to_numpy(), index=key)
        idx = pd.MultiIndex.from_arrays([occ["symbol"], conf])
        keep = found.reindex(idx)
        longs = (occ["side"] == "LONG").to_numpy()
        test = (pd.to_datetime(occ["confirmed"]).dt.year >= 2016).to_numpy()
        have = keep.notna().to_numpy()
        typer.echo(f"long turns (test years) with futures data: {have[longs & test].mean():.0%}")
        return pd.Series(keep.fillna(False).astype(bool).to_numpy(), index=occ.index)
    mood = pcr_mood(fo)
    return pd.Series(conf.map(mood).fillna(False).astype(bool).to_numpy(), index=occ.index)


@patterns_app.command("oi-gainers")
def patterns_oi_gainers(
    universe: Annotated[str, typer.Option(help="Membership file under the config directory")]
    = "universe/nifty100.csv",
    start: Annotated[str, typer.Option(help="First signal date")] = "2016-01-01",
    end: Annotated[str, typer.Option(help="Last date (before the holdout)")] = "2026-04-30",
    config_dir: ConfigDir = None,
) -> None:
    """D46 test C: futures up 2%+ with futures OI up 10%+ in a day; buy the next open, stop at that
    day's low, the D40 trade. Judged like D41 against every long swing turn."""
    cfg = load_config(config_dir)
    try:
        check_split(cfg, _date(start), _date(end), "research")
        u = load_universe_named(cfg, universe)
    except (TrademindError, ValueError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    a, b = _date(start), _date(end)
    gainers = oi_gainers(per_symbol(_fo_table()))
    gainers = gainers[(gainers["date"] >= a) & (gainers["date"] <= b)]
    members = {sym: [st for st in u.stints if st.kite_symbol == sym] for sym in set(gainers["symbol"])}
    store = ParquetStore(runtime_paths().bars_dir)
    slip = slippage_fraction(Segment.EQ_DELIVERY, cfg.costs)
    rows = []
    for sym, g in gainers.groupby("symbol"):
        ss = members.get(sym) or []
        days_in = [dd for dd in g["date"] if any(st.covers(dd) for st in ss)]
        if not days_in:
            continue
        d = store.read(sym, "day", date(2015, 12, 1), b).reset_index(drop=True)
        if d.empty:
            continue
        o, h, lo, c = (d[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
        dd_ = d["ts"].dt.tz_convert(IST).dt.date.to_numpy()
        pos = {x: i for i, x in enumerate(dd_)}
        for day in days_in:
            i = pos.get(day)
            if i is None:
                continue
            t = simulate(o, h, lo, c, i + 1, True, float(lo[i]), WordRule(), slip, cfg)
            if t is not None:
                rows.append({"symbol": sym, "confirmed": day, "word": "oi_gainer", "side": "LONG", **t})
    ev = pd.DataFrame(rows)
    base_path = runtime_paths().data_dir / "patterns" / f"words_{WORD_LENGTH}.parquet"
    if ev.empty or not base_path.exists():
        typer.echo("error: no events, or run `trademind patterns count` first for the baseline", err=True)
        raise typer.Exit(2)
    base = pd.read_parquet(base_path)
    base = base[base["side"] == "LONG"][["symbol", "confirmed", "word", "side", "net_r"]]
    both = pd.concat([ev.assign(is_event=True), base.assign(is_event=False)], ignore_index=True)
    wf = fixed_rule(both, cfg.settings.validation.holdout_start, both["is_event"])
    settings = {"test": "oi_gainers", "gain_ret": GAIN_RET, "gain_oi": GAIN_OI, "rule": asdict(WordRule())}
    sh = select_settings_hash(settings)
    ledger = ResearchLedger(ledger_dir(cfg))
    ledger.record_hypothesis(Hypothesis("oi_gainers", SELECT_VERSION, "day", sh, u.id),
                             run_id=f"t29-{sh}", period_start=a, period_end=b, source="parquet")
    k = ledger.distinct_hypotheses()
    g = select_gate(wf, k, cfg.settings.validation)
    typer.echo(f"OI gainer days (test C): {len(ev)} trades on {ev['symbol'].nunique()} stocks, {a}..{b}, "
               f"Bonferroni k={k}. 'all longs' columns are every long swing turn (the baseline).\n")
    typer.echo(select_report(wf, g))


def _word_hypothesis(length: int, context: str, timeframe: str) -> tuple[str, str]:
    """(strategy id, settings hash) of a pattern-word test: the ledger key for walkforward and holdout."""
    word_settings: dict = {"length": length, "size_cuts": list(SIZE_CUTS), "atr_mult": ATR_MULT,
                           "rule": asdict(WordRule())}
    if context != "none":  # step 3's hypothesis key stays as it was recorded
        word_settings["context"] = context
    if timeframe != "day":
        word_settings |= {"timeframe": timeframe, "sides": ["LONG", "SHORT"], "first_test_year": 2019}
    if context == "trend_strong":
        word_settings |= {"strong_touches": STRONG_TOUCHES, "market_sma": 200}
    if context == "oi_buildup":
        word_settings |= {"buildup_days": BUILDUP_DAYS, "jump": JUMP}
    if context == "pcr_mood":
        word_settings |= {"pcr_window": PCR_WINDOW, "pcr_min": PCR_MIN}
    if context == "votes":
        word_settings |= {"strong_touches": STRONG_TOUCHES, "market_sma": 200, "stock_sma": 50,
                          "min_votes": MIN_VOTES}
    hyp_id = "pattern_words" if context == "none" else f"pattern_words+{context}"
    return hyp_id, select_settings_hash(word_settings)


@patterns_app.command("holdout")
def patterns_holdout(
    context: Annotated[str, typer.Option(help="The frozen rule to check: oi_buildup (D47)")] = "oi_buildup",
    universe: Annotated[str, typer.Option(help="Membership file under the config directory")]
    = "universe/nifty100.csv",
    config_dir: ConfigDir = None,
) -> None:
    """One holdout look (D47) for a frozen daily pattern rule: occurrences confirmed in the fixed
    holdout window, data read only to its end, recorded in ledger/holdout_looks.jsonl."""
    if context != "oi_buildup":
        typer.echo("error: only oi_buildup has an owner-approved holdout look (D47)", err=True)
        raise typer.Exit(2)
    cfg = load_config(config_dir)
    v = cfg.settings.validation
    window = (v.holdout_start, v.holdout_end)
    check_split(cfg, *window, "holdout")
    u = load_universe_named(cfg, universe)
    hyp_id, sh = _word_hypothesis(WORD_LENGTH, context, "day")
    h = Hypothesis(hyp_id, SELECT_VERSION, "day", sh, u.id)
    ledger = ResearchLedger(ledger_dir(cfg))
    if h.key not in {r["key"] for r in ledger.hypotheses()}:
        typer.echo(f"error: no research run of {h.key} in the ledger: run the walkforward first", err=True)
        raise typer.Exit(2)
    used = ledger.looks(hyp_id, window)
    if len(used) >= v.max_holdout_evals:
        typer.echo(f"error: {hyp_id} has used its {v.max_holdout_evals} holdout looks", err=True)
        raise typer.Exit(2)
    store = ParquetStore(runtime_paths().bars_dir)
    rows = []
    for sym in u.data_symbols():
        ss = [st for st in u.stints if st.kite_symbol == sym]
        if not any(st.start <= window[1] and (st.end is None or st.end >= window[0]) for st in ss):
            continue
        d = store.read(sym, "day", date(2009, 1, 1), window[1])
        if d.empty:
            continue
        for ev in symbol_events(d, sym, cfg, WORD_LENGTH):
            day = ev["confirmed"]
            if ev["side"] == "LONG" and window[0] <= day <= window[1] and any(st.covers(day) for st in ss):
                rows.append(ev)
    occ = pd.DataFrame(rows)
    fo = _fo_table()
    fo = fo[pd.to_datetime(fo["date"]).dt.date <= window[1]]
    lb = long_buildup(per_symbol(fo))
    found = pd.Series(lb["buildup"].to_numpy(), index=pd.MultiIndex.from_arrays([lb["symbol"], lb["date"]]))
    keep = found.reindex(pd.MultiIndex.from_arrays([occ["symbol"], occ["confirmed"]])).fillna(False)
    kept = occ[keep.astype(bool).to_numpy()]
    r = kept["net_r"].to_numpy(dtype=float)
    n, mean = len(r), (float(r.mean()) if len(r) else float("nan"))
    passed = n >= v.min_holdout_trades and mean > 0
    ledger.record_look(h, window=window, period=window, research_run_id=f"t26-{sh}",
                       holdout_run_id=f"t29h-{sh}", passed=passed, source="parquet")
    out = runtime_paths().data_dir / "patterns" / f"holdout_{context}.parquet"
    kept.to_parquet(out, index=False)
    win = r > 0
    typer.echo(f"Holdout look {len(used) + 1} of {v.max_holdout_evals} for {hyp_id}, "
               f"{window[0]}..{window[1]}")
    typer.echo(f"all long turns in the window: {len(occ)}, mean net R {occ['net_r'].mean():+.3f}, "
               f"win rate {(occ['net_r'] > 0).mean():.1%}")
    typer.echo(f"test A kept: {n} trades, mean net R {mean:+.3f}, win rate {win.mean():.1%}, "
               f"avg win {r[win].mean():+.2f}R, avg loss {r[~win].mean():+.2f}R, "
               f"max drawdown {max_drawdown(r):.1f}R")
    by_month = kept.assign(m=pd.to_datetime(kept["confirmed"]).dt.strftime("%Y-%m")).groupby("m")["net_r"]
    for m, s in by_month:
        typer.echo(f"  {m}: {len(s)} trades, mean {s.mean():+.3f}R, win rate {(s > 0).mean():.0%}")
    typer.echo(f"exits: {kept['exit_reason'].value_counts().to_dict()}")
    verdict = "PASS" if passed else "FAIL"
    typer.echo(f"\nVERDICT: {verdict} (needs {v.min_holdout_trades}+ trades and mean > 0)")


D50_START = "2026-12-02"


@patterns_app.command("paper")
def patterns_paper(
    since: Annotated[str, typer.Option(help="First confirmation date of the forward test (D50)")]
    = D50_START,
    universe: Annotated[str, typer.Option(help="Membership file under the config directory")]
    = "universe/nifty100.csv",
    download: Annotated[bool, typer.Option(help="Fetch the latest day candles from Kite first")] = True,
    config_dir: ConfigDir = None,
) -> None:
    """D50 forward paper, run each evening after the close: tomorrow's entries (strong close, stop
    more than 2% away), open trades marked at the close, and the closed-trade record. Paper only."""
    cfg = load_config(config_dir)
    start = _date(since)
    now = _now()
    u = load_universe_named(cfg, universe)
    symbols = sorted({st.kite_symbol for st in u.stints if st.kite_symbol
                      and st.start <= now.date() and (st.end is None or st.end >= start)})
    store = ParquetStore(runtime_paths().bars_dir)
    if download:
        _, _, gateway, directory = _kite(now.date())
        source = KiteSource(gateway, directory)
        for sym in symbols:
            try:
                df = source.get_bars(sym, "day", now.date() - timedelta(days=45), now.date())
            except KeyError:
                continue
            if not df.empty:
                store.write(sym, "day", df)
    # today's candle is only final after the close
    last_day = now.date() if now.time() >= dtime(16, 0) else now.date() - timedelta(days=1)
    rows = []
    for sym in symbols:
        d = store.read(sym, "day", date(2023, 1, 1), last_day)
        if d.empty:
            continue
        ss = [st for st in u.stints if st.kite_symbol == sym]
        rows += [r for r in fp_scan(d, sym, cfg, start) if any(st.covers(r["confirmed"]) for st in ss)]
    ev = pd.DataFrame(rows)
    out_dir = runtime_paths().data_dir / "paper_patterns"
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger = ResearchLedger(ledger_dir(cfg))
    sh = select_settings_hash({"rule": asdict(WordRule()), "min_close_loc": FP_MIN_CLOSE_LOC,
                               "min_stop_pct": FP_MIN_STOP_PCT, "since": since})
    if since == D50_START:  # other start dates are looks at the past, not the forward test
        ledger.record_hypothesis(Hypothesis("pattern_words+entry_filter", "1", "day", sh, u.id),
                                 run_id=f"d50-{sh}", period_start=start, period_end=last_day, source="kite")
    typer.echo(f"D50 forward paper, confirmations from {since}, data through {last_day}")
    if ev.empty:
        typer.echo("no swing turns yet")
        return
    ev.to_parquet(out_dir / "trades.parquet", index=False)
    pend = ev[ev["status"] == "pending"]
    typer.echo(f"\nBuy at the next open ({len(pend)}):")
    for r in pend.itertuples():
        typer.echo(f"  {r.symbol}: stop {r.stop:.2f} (take only if the open is more than 2% above it), "
                   f"target 2R from the fill, exit after 20 sessions")
    opn = ev[ev["status"] == "open"]
    typer.echo(f"\nOpen ({len(opn)}):")
    for r in opn.itertuples():
        typer.echo(f"  {r.symbol}: in {r.entry_date} at {r.entry:.2f}, stop {r.stop:.2f}, "
                   f"target {r.target:.2f}, now {r.net_r:+.2f}R after {r.days_held} sessions")
    s = fp_summary(ev)
    skipped = ev[ev["status"] == "skipped"]["why"].str.split(" ").str[0].value_counts().to_dict()
    typer.echo(f"\nClosed: {s['closed']} trades, win rate {s['win_rate']:.0%}, mean {s['mean_r']:+.3f}R, "
               f"total {s['sum_r']:+.1f}R (judged at 100, D50). Skipped turns: {skipped}")


@patterns_app.command("walkforward")
def patterns_walkforward(
    universe: Annotated[str, typer.Option(help="Membership file the occurrences were counted on")]
    = "universe/nifty100.csv",
    length: Annotated[int, typer.Option(help="Swings per word (as counted)")] = WORD_LENGTH,
    context: Annotated[str, typer.Option(help="none (step 3) | level: split words by whether the turn "
                                         "was at a support or resistance level (step 5, D42) | "
                                         "trend_strong: every long turn with the Nifty above its 200-day "
                                         "average, at a level with 3+ touches (step 6, D43) | votes: "
                                         "2+ of shape, strong level, stock and market trend (D45) | "
                                         "oi_buildup | pcr_mood (D46)")] = "none",
    timeframe: Annotated[str, typer.Option(help="day | 15minute (both sides, test years from 2019, D44)")]
    = "day",
    config_dir: ConfigDir = None,
) -> None:
    """Step 3 (T26, D41): pick words on past years only, take them in the next year, judge all test
    years together. Records the procedure as one hypothesis in the research ledger."""
    cfg = load_config(config_dir)
    suffix = "" if timeframe == "day" else f"_{timeframe}"
    path = runtime_paths().data_dir / "patterns" / f"words_{length}{suffix}.parquet"
    if not path.exists():
        typer.echo("error: run `trademind patterns count` first", err=True)
        raise typer.Exit(2)
    occ = pd.read_parquet(path)
    try:
        u = load_universe_named(cfg, universe)
        if context == "trend_strong":
            occ = occ.assign(market_up=_market_above_sma(cfg, occ["confirmed"], 200))
            wf = fixed_rule(occ, cfg.settings.validation.holdout_start, rule_trend_strong(occ))
        elif context in ("oi_buildup", "pcr_mood"):
            wf = fixed_rule(occ, cfg.settings.validation.holdout_start, _oi_keep(occ, context))
        elif context == "votes":
            shapes = walk_forward_words(occ, cfg.settings.validation.holdout_start)
            picks = {y.year: y.picked for y in shapes.years}
            occ = occ.assign(market_up=_market_above_sma(cfg, occ["confirmed"], 200),
                             stock_up=_stocks_above_sma(occ, 50))
            v = votes(occ, picks)
            wf = fixed_rule(occ, cfg.settings.validation.holdout_start, v["votes"] >= MIN_VOTES)
            longs = occ["side"] == "LONG"
            test = pd.to_datetime(occ["confirmed"]).dt.year >= 2016
            share = v[longs & test][["shape", "level", "stock_up", "market_up"]].mean()
            typer.echo("share of long turns (test years) with each vote: "
                       + ", ".join(f"{k} {x:.0%}" for k, x in share.items()))
        else:
            intraday = timeframe != "day"
            wf = walk_forward_words(occ, cfg.settings.validation.holdout_start, context,
                                    sides=("LONG", "SHORT") if intraday else ("LONG",),
                                    first_test_year=2019 if intraday else 2016)
    except (TrademindError, ValueError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    ledger = ResearchLedger(ledger_dir(cfg))
    first, last = pd.to_datetime(occ["confirmed"]).min().date(), pd.to_datetime(occ["confirmed"]).max().date()
    hyp_id, sh = _word_hypothesis(length, context, timeframe)
    ledger.record_hypothesis(Hypothesis(hyp_id, SELECT_VERSION, timeframe, sh, u.id),
                             run_id=f"t26-{sh}", period_start=first, period_end=last, source="parquet")
    k = ledger.distinct_hypotheses()
    g = select_gate(wf, k, cfg.settings.validation)
    typer.echo(f"Walk-forward ({timeframe}, {context}): {len(wf.years)} test years, {len(occ)} occurrences "
               f"({first}..{last}), Bonferroni k={k}\n")
    typer.echo(select_report(wf, g))
    out = runtime_paths().data_dir / "patterns" / f"walkforward_{length}_{context}{suffix}.parquet"
    wf.kept.to_parquet(out, index=False)
    typer.echo(f"\nkept trades written to {out.resolve()}")


@app.command("record")
def record(
    until: Annotated[str, typer.Option(help="Stop time, HH:MM (IST)")] = "15:40",
    universe: Annotated[str, typer.Option(help="Membership file for today's stocks")]
    = "universe/nifty100.csv",
    min_free_gb: Annotated[float, typer.Option(help="Refuse to start with less free disk than this")] = 1.0,
    config_dir: ConfigDir = None,
) -> None:
    """T28 (D48): record live depth, estimated buy/sell volume and option OI until `until`.
    Read-only. Run after `trademind login`; a restart the same day carries on into the same files."""
    cfg = load_config(config_dir)
    data_dir = runtime_paths().data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(data_dir).free / 1e9
    if free < min_free_gb:
        typer.echo(f"error: only {free:.1f} GB free; recording needs at least {min_free_gb:g} GB", err=True)
        raise typer.Exit(2)
    now = _now()
    today = now.date()
    hh, mm = (int(x) for x in until.split(":"))
    end = at(today, dtime(hh, mm))
    if now >= end:
        typer.echo(f"it is past {until}: nothing to record today")
        return
    key, token, _, directory = _kite(today)
    members = set(load_universe_named(cfg, universe).tradable_on(today))
    base = base_instruments(directory.dump, members, today)
    out_dir = data_dir / "live_recorded" / today.isoformat()
    rec = Recorder(dict(base), out_dir)
    index_name = {t: i.underlying for t, i in base.items() if i.kind == "index"}
    steps = {name: strike_step(directory.dump, name, today) for name in INDICES.values()}
    spot: dict[str, float] = {}
    centres: dict[str, float] = {}

    def on_raw(ticks: list[dict], received: pd.Timestamp) -> None:
        rec.on_ticks(ticks, received)
        for tk in ticks:
            name = index_name.get(int(tk.get("instrument_token", -1)))
            if name and tk.get("last_price"):
                spot[name] = float(tk["last_price"])

    stream = RawTickStream(key, token, {t: i.symbol for t, i in base.items()}, on_raw, _now)
    kinds = {k: sum(i.kind == k for i in base.values()) for k in ("stock", "index", "fut")}
    typer.echo(f"recording {kinds['stock']} stocks, {kinds['index']} indices, {kinds['fut']} index futures "
               f"until {until} into {out_dir.resolve()} ({free:.1f} GB free); options from 09:15")
    open_t, close_t = cfg.settings.session.open, dtime(15, 30)
    stream.start()
    last_note = now
    try:
        with keep_awake():
            while (now := _now()) < end:
                rec.clock(now, in_market=open_t <= now.time() <= close_t)
                if now.time() >= open_t:
                    for name, s in list(spot.items()):
                        if name in centres and not needs_recenter(centres[name], s, steps[name]):
                            continue
                        opts = option_instruments(directory.dump, name, s, today)
                        new = {t: i for t, i in opts.items() if t not in rec.instruments}
                        centres[name] = s
                        if new:
                            rec.add_instruments(new, f"{now:%H:%M} {name} at {s:.0f}: +{len(new)} options")
                            stream.add_tokens({t: i.symbol for t, i in new.items()})
                            typer.echo(f"{now:%H:%M} {name} at {s:.0f}: recording {len(new)} more options")
                if now - last_note >= pd.Timedelta(minutes=15):
                    typer.echo(f"{now:%H:%M} {rec.meta['ticks']} ticks, {rec.meta['flushes']} saves, "
                               f"{len(rec.meta['stalls'])} stalls, {stream.reconnects} reconnects")
                    last_note = now
                time.sleep(1)
    except KeyboardInterrupt:
        typer.echo("stopped by hand")
    finally:
        stream.stop()
        rec.meta["reconnects"] = stream.reconnects
        rec.finish(_now())
    typer.echo(f"done: {rec.meta['ticks']} ticks, {len(rec.meta['stalls'])} stalls; "
               f"files in {out_dir.resolve()}")


options_app = typer.Typer(no_args_is_help=True, help="Index option tests on daily option prices (D49)")
app.add_typer(options_app, name="options")


@options_app.command("expiry")
def options_expiry(
    end: Annotated[str, typer.Option(help="Last date (before the holdout)")] = "2026-04-30",
    config_dir: ConfigDir = None,
) -> None:
    """D49: expiry-day straddles on NIFTY and BANKNIFTY, open-to-close long and short, and
    previous-close-to-close short; each test and index one ledger hypothesis."""
    cfg = load_config(config_dir)
    v = cfg.settings.validation
    last = _date(end)
    check_split(cfg, date(2016, 1, 1), last, "research")
    path = runtime_paths().data_dir / "fo" / "index_options.parquet"
    if not path.exists():
        typer.echo("error: run `trademind data fo-options` first", err=True)
        raise typer.Exit(2)
    opts = pd.read_parquet(path)
    opts = opts[pd.to_datetime(opts["date"]).dt.date <= last]
    store = ParquetStore(runtime_paths().bars_dir)
    ledger = ResearchLedger(ledger_dir(cfg))
    slip_bps = cfg.costs.slippage_bps[Segment.OPT]
    settings = {"tests": list(EXPIRY_TESTS), "ref_lot": REF_LOT, "slip_bps": slip_bps}
    sh = select_settings_hash(settings)
    hyps = [(t, s) for t in EXPIRY_TESTS for s in REF_LOT]
    for t, s in hyps:
        ledger.record_hypothesis(Hypothesis(f"expiry_{t}", "1", s, sh, "index"), run_id=f"d49-{sh}",
                                 period_start=date(2016, 1, 1), period_end=last, source="parquet")
    k = ledger.distinct_hypotheses()
    confidence = 1 - 0.05 / k
    out = []
    typer.echo(f"Expiry-day straddles (D49), 2016..{last}, Bonferroni k={k}; net as % of premium\n")
    typer.echo("| index | test | trades | win rate | mean net % | median % | worst day % | lower bound % "
               "| positive years | before / after 2024-11-20 | verdict |")
    typer.echo("|---|---|---|---|---|---|---|---|---|---|---|")
    for s, idx_sym in (("NIFTY", "NIFTY 50"), ("BANKNIFTY", "NIFTY BANK")):
        d = store.read(idx_sym, "day", date(2015, 12, 1), last)
        index_day = d.assign(day=d["ts"].dt.tz_convert(IST).dt.date).set_index("day")[["open", "close"]]
        for t in EXPIRY_TESTS:
            tr = expiry_trades(opts, index_day, s, t, cfg.costs)
            out.append(tr)
            if tr.empty:
                typer.echo(f"| {s} | {t} | 0 | | | | | | | | no data |")
                continue
            r = tr["net_pct"].to_numpy(dtype=float)
            lb = bootstrap_lower_bound(r, confidence, v.bootstrap_resamples, v.bootstrap_seed)
            years = pd.to_datetime(tr["date"]).dt.year
            yr = tr.assign(y=years).groupby("y")["net_pct"].agg(["count", "mean"])
            counted = yr[yr["count"] >= v.min_trades_per_year]
            pos = int((counted["mean"] > 0).sum())
            stable = len(counted) > 0 and Fraction(pos, len(counted)) >= v.min_positive_year_share
            passed = len(r) >= 100 and lb > 0 and stable
            before = tr.loc[pd.to_datetime(tr["date"]).dt.date < SEBI_CHANGE, "net_pct"].mean()
            after = tr.loc[pd.to_datetime(tr["date"]).dt.date >= SEBI_CHANGE, "net_pct"].mean()
            typer.echo(f"| {s} | {t} | {len(r)} | {(r > 0).mean():.1%} | {r.mean():+.1%} | "
                       f"{np.median(r):+.1%} | "
                       f"{r.min():+.0%} | {lb:+.1%} | {pos}/{len(counted)} | {before:+.1%} / {after:+.1%} | "
                       f"{'PASS' if passed else 'fail'} |")
    allt = pd.concat(out, ignore_index=True)
    dest = runtime_paths().data_dir / "fo" / "expiry_trades.parquet"
    allt.to_parquet(dest, index=False)
    by_year = allt.assign(y=pd.to_datetime(allt["date"]).dt.year).pivot_table(
        index="y", columns=["symbol", "test"], values="net_pct", aggfunc="mean")
    typer.echo("\nMean net % of premium by year:\n")
    typer.echo((by_year * 100).round(1).to_string())
    typer.echo(f"\ntrades written to {dest.resolve()}")


LEARN_START, LEARN_END = "<!-- learn:auto:start -->", "<!-- learn:auto:end -->"


def _learn_sets(cfg: AppConfig) -> list[tuple[str, pd.DataFrame]]:
    """Every saved trade set: the baselines, each walk-forward pick, the holdout look, the expiry
    straddles and the forward paper. Daily sets get MFE from the daily occurrence table."""
    root = runtime_paths().data_dir
    out: list[tuple[str, pd.DataFrame]] = []
    words = root / "patterns" / "words_4.parquet"
    base = None
    if words.exists():
        w = pd.read_parquet(words)
        w = w[(w["side"] == "LONG") & (pd.to_datetime(w["confirmed"]).dt.year >= 2016)]
        w = w.assign(market_up=_market_above_sma(cfg, w["confirmed"], 200))
        base = w
        out.append(("daily: every long swing turn (2016+)", w))
    names = {
        "none": "daily: shapes picked walk-forward (D41)",
        "level": "daily: shapes + levels (D42)",
        "trend_strong": "daily: Nifty uptrend + strong level (D43)",
        "votes": "daily: 2+ of 4 votes (D45)",
        "oi_buildup": "daily: + futures long build-up (D46 A)",
        "pcr_mood": "daily: + Nifty PCR mood (D46 B)",
    }
    for ctx, label in names.items():
        f = root / "patterns" / f"walkforward_4_{ctx}.parquet"
        if f.exists() and base is not None:
            k = pd.read_parquet(f)[["symbol", "confirmed", "side", "net_r"]]
            k["confirmed"] = pd.to_datetime(k["confirmed"]).dt.date
            b = base.assign(confirmed=pd.to_datetime(base["confirmed"]).dt.date)
            m = k.merge(b.drop(columns=["net_r"]), on=["symbol", "confirmed", "side"], how="left")
            out.append((label, m.drop_duplicates(["symbol", "confirmed", "side"])))
    more = [(root / "patterns" / "holdout_oi_buildup.parquet", "holdout May-Oct 2026: long build-up (D47)"),
            (root / "patterns" / "words_4_15minute.parquet", "15-minute: every swing turn (D44)")]
    for f, label in more:
        if f.exists():
            out.append((label, pd.read_parquet(f)))
    exp = root / "fo" / "expiry_trades.parquet"
    if exp.exists():
        e = pd.read_parquet(exp)
        for (sym, test), g in e.groupby(["symbol", "test"]):
            out.append((f"expiry {sym} {test} (D49, % of premium)", g.assign(net_r=g["net_pct"])))
    paper = root / "paper_patterns" / "trades.parquet"
    if paper.exists():
        p = pd.read_parquet(paper)
        p = p[(p["status"] == "closed") & (pd.to_datetime(p["confirmed"]).dt.date >= _date(D50_START))]
        if len(p):
            out.append(("forward paper: entry rule (D50)", p))
    db_path = runtime_paths().data_dir / "journal.sqlite"
    if db_path.exists():
        try:
            journal = Journal(runtime_paths().database_url)
            runs = journal.read_runs(50)
            seen_inst: set[str] = set()
            for _, run in runs.iterrows():
                if run.get("status") != "done" or run.get("source") == "synthetic":
                    continue
                if run.get("data_split") == "holdout":
                    continue
                trades = journal.read_trades(str(run["run_id"]))
                if trades.empty:
                    continue
                for iid, grp in trades.groupby("instance_id", sort=True):
                    tag = f"{run['data_split']}:{iid}"
                    if tag in seen_inst:
                        continue
                    seen_inst.add(tag)
                    norm = from_journal_trades(grp)
                    if len(norm) >= 10:
                        out.append((f"journal {run['data_split']}: {iid}", norm))
        except Exception as exc:
            log.warning("could not load journal sets for learn: %s", exc)
    return out


@app.command("learn")
def learn(
    write: Annotated[bool, typer.Option(help="Also update the automatic part of docs/FINDINGS.md")] = False,
    config_dir: ConfigDir = None,
) -> None:
    """T32 learning loop: diagnose every saved test (edge before and after costs, traps, give-backs,
    regime, decay, stability) and propose the next test by fixed rules. Proposals go to the owner."""
    cfg = load_config(config_dir)
    rows, notes = [], []
    for label, df in _learn_sets(cfg):
        d = diagnose(df, label)
        pos, tot = d.positive_years
        rows.append(f"| {label} | {d.n} | {d.win_rate:.0%} | {fmt(d.gross_r)} | {fmt(d.cost_r)} | "
                    f"{fmt(d.net_r)} | {fmt(d.trap, '%')} | {fmt(d.giveback, '%')} | {pos}/{tot} | "
                    f"{fmt(d.up_r)} / {fmt(d.down_r)} |")
        props = propose(d)
        if props:
            notes.append(f"**{label}**")
            notes += [f"- {p.problem} ({p.evidence}). Next: {p.next_test}." for p in props]
            notes.append("")
    table = ["| test | trades | win rate | gross R | cost R | net R | traps | give-backs | positive years "
             "| net R, Nifty up / down |", "|---|---|---|---|---|---|---|---|---|---|", *rows]
    body = "\n".join(table + ["", "### What the rules say to try next", "", *notes])
    typer.echo(body)
    if write:
        path = Path(cfg.config_dir).parent / "docs" / "FINDINGS.md"
        text = path.read_text(encoding="utf-8")
        if LEARN_START not in text or LEARN_END not in text:
            typer.echo(f"error: {path} has no automatic section markers", err=True)
            raise typer.Exit(2)
        head, rest = text.split(LEARN_START, 1)
        _, tail = rest.split(LEARN_END, 1)
        stamp = f"Updated by `trademind learn --write` on {_now():%Y-%m-%d %H:%M}.\n\n"
        new = f"{head}{LEARN_START}\n{stamp}{body}\n{LEARN_END}{tail}"
        path.write_text(new, encoding="utf-8", newline="\n")
        typer.echo(f"\nupdated {path.resolve()}")


@app.command("momentum")
def momentum(
    end: Annotated[str, typer.Option(help="Last date (before the holdout)")] = "2026-04-30",
    universe: Annotated[str, typer.Option(help="Membership file under the config directory")]
    = "universe/nifty100.csv",
    config_dir: ConfigDir = None,
) -> None:
    """T33 (D52): top-30 momentum on the point-in-time Nifty 100, rebalanced each June and December,
    against an equal-weight portfolio of every member; one ledger hypothesis."""
    cfg = load_config(config_dir)
    v = cfg.settings.validation
    last = _date(end)
    check_split(cfg, date(2010, 1, 1), last, "research")
    u = load_universe_named(cfg, universe)
    store = ParquetStore(runtime_paths().bars_dir)
    cols = {}
    for sym in u.data_symbols():
        d = store.read(sym, "day", date(2009, 1, 1), last)
        if len(d):
            s = d.set_index(d["ts"].dt.tz_convert(IST).dt.date)["close"].astype(float)
            cols[sym] = s[~s.index.duplicated(keep="last")]  # a few stored day files repeat a date
    nifty = store.read("NIFTY 50", "day", date(2009, 1, 1), last)
    nifty = nifty.set_index(nifty["ts"].dt.tz_convert(IST).dt.date)["close"].astype(float)
    nifty = nifty[~nifty.index.duplicated(keep="last")]
    closes = pd.DataFrame(cols).reindex(nifty.index).sort_index()
    dates = list(closes.index)
    rebal = rebalance_rows(dates, date(2010, 6, 1), last)
    end_row = len(dates) - 1
    notional = 1_000_000 / MOM_TOP
    side = (compute_costs(Segment.EQ_DELIVERY, notional, 0.0, cfg.costs).total
            + compute_costs(Segment.EQ_DELIVERY, 0.0, notional, cfg.costs).total) / (2 * notional)
    rate = side + slippage_fraction(Segment.EQ_DELIVERY, cfg.costs)

    def members_on(d: date) -> list[str]:
        return sorted(u.tradable_on(d))

    mom = mom_backtest(closes, members_on, rebal, end_row, mom_top_n(), rate)
    bench = mom_backtest(closes, members_on, rebal, end_row, mom_all, rate)
    pm, pb = pd.DataFrame(mom.periods), pd.DataFrame(bench.periods)
    excess = (pm["return"] - pb["return"]).to_numpy()
    ledger = ResearchLedger(ledger_dir(cfg))
    mom_settings = {"top": MOM_TOP, "short": 126, "long": 252, "rebalance": "Jun/Dec", "rate": rate}
    sh = select_settings_hash(mom_settings)
    ledger.record_hypothesis(Hypothesis("momentum_30", "1", "day", sh, u.id), run_id=f"d52-{sh}",
                             period_start=dates[rebal[0]], period_end=last, source="parquet")
    k = ledger.distinct_hypotheses()
    lb = bootstrap_lower_bound(excess, 1 - 0.05 / k, v.bootstrap_resamples, v.bootstrap_seed)
    yearly = pd.DataFrame({"mom": mom.equity, "bench": bench.equity})
    yearly.index = pd.to_datetime(yearly.index)
    yr = yearly.resample("YE").last().pct_change()
    yr.iloc[0] = yearly.resample("YE").last().iloc[0] / yearly.iloc[0] - 1
    beat = int((yr["mom"] > yr["bench"]).sum())
    n_eq = nifty.loc[mom.equity.index[0]:]
    typer.echo(f"Momentum top {MOM_TOP} vs equal-weight members, {dates[rebal[0]]}..{dates[end_row]}, "
               f"{len(pm)} half-years, cost {rate:.3%} of traded value, Bonferroni k={k}\n")
    typer.echo("| year | momentum | equal weight | Nifty 50 |\n|---|---|---|---|")
    ny = n_eq.copy()
    ny.index = pd.to_datetime(ny.index)
    nyr = ny.resample("YE").last().pct_change()
    nyr.iloc[0] = ny.resample("YE").last().iloc[0] / ny.iloc[0] - 1
    for y, r in yr.iterrows():
        typer.echo(f"| {y.year} | {r['mom']:+.1%} | {r['bench']:+.1%} | {nyr.get(y, float('nan')):+.1%} |")
    typer.echo(f"\nCAGR: momentum {mom_cagr(mom.equity):.1%}, equal weight {mom_cagr(bench.equity):.1%}, "
               f"Nifty 50 {mom_cagr(n_eq):.1%} (prices only, no dividends)")
    typer.echo(f"Max drawdown: momentum {mom_dd(mom.equity):.1%}, equal weight {mom_dd(bench.equity):.1%}")
    typer.echo(f"Average turnover per rebalance: {pm['turnover'].mean():.0%}, cost per rebalance "
               f"{pm['cost'].mean():.2%}")
    stable = Fraction(beat, len(yr)) >= v.min_positive_year_share
    passed = lb > 0 and stable
    typer.echo(f"\nHalf-year excess over equal weight: mean {excess.mean():+.2%}, lower bound {lb:+.2%}; "
               f"beat it in {beat}/{len(yr)} years")
    typer.echo(f"VERDICT: {'PASS' if passed else 'FAIL'} (lower bound > 0 and beat in 2/3 of years)")
    typer.echo(f"Latest holdings ({pm.iloc[-1]['start']}): {pm.iloc[-1]['holdings']}")
    out = runtime_paths().data_dir / "momentum"
    out.mkdir(parents=True, exist_ok=True)
    pm.to_parquet(out / "periods.parquet", index=False)


ARENA_START, ARENA_END = "<!-- arena:auto:start -->", "<!-- arena:auto:end -->"
RESEARCH_END = date(2026, 4, 30)


@app.command("loop")
def closed_loop(
    universe: Annotated[str, typer.Option(help="Membership file under the config directory")]
    = "universe/nifty100.csv",
    download: Annotated[bool, typer.Option(help="Fetch the latest day candles from Kite first")] = True,
    evolve: Annotated[bool, typer.Option(help="Evolve new child variants from top performers")] = True,
    record_ledger: Annotated[
        bool, typer.Option(help="Record all loop variants in the global ledger at birth")
    ] = False,
    write: Annotated[bool, typer.Option(help="Also update the closed-loop part of docs/FINDINGS.md")] = False,
    config_dir: ConfigDir = None,
) -> None:
    """T34 closed loop (D53), run each evening after the close: diagnose, turn proposals into frozen
    paper variants, run them side by side on new days, score them against the control, and retire
    or flag them for owner review. Paper only."""
    cfg = load_config(config_dir)
    v = cfg.settings.validation
    now = _now()
    u = load_universe_named(cfg, universe)
    store = ParquetStore(runtime_paths().bars_dir)
    root = runtime_paths().data_dir / "arena"
    symbols = sorted(u.data_symbols())
    if download:
        _, _, gateway, directory = _kite(now.date())
        source = KiteSource(gateway, directory)
        for sym in [*symbols, cfg.settings.market_symbol]:
            if sym != cfg.settings.market_symbol and not any(
                    st.kite_symbol == sym and (st.end is None or st.end >= now.date() - timedelta(days=60))
                    for st in u.stints):
                continue
            try:
                df = source.get_bars(sym, "day", now.date() - timedelta(days=45), now.date())
            except KeyError:
                continue
            if not df.empty:
                store.write(sym, "day", df)
    last_day = now.date() if now.time() >= dtime(16, 0) else now.date() - timedelta(days=1)

    # 1. diagnose the baseline and evolve frozen variants from tomorrow
    words = runtime_paths().data_dir / "patterns" / "words_4.parquet"
    if not words.exists():
        typer.echo("error: run `trademind patterns count` first", err=True)
        raise typer.Exit(2)
    w = pd.read_parquet(words)
    w = w[(w["side"] == "LONG") & (pd.to_datetime(w["confirmed"]).dt.year >= 2016)]
    w = w.assign(market_up=_market_above_sma(cfg, w["confirmed"], 200))
    base = diagnose(w, "every daily long swing turn (2016+)")
    path = root / "variants.json"
    trades_path = root / "trades.parquet"
    prev_trades = pd.read_parquet(trades_path) if trades_path.exists() else pd.DataFrame()
    born = last_day + timedelta(days=1)
    existing = arena.load_variants(path)
    variants = (
        arena.evolve(existing, prev_trades, base, born)
        if evolve
        else arena.merge(existing, arena.generate(base, born))
    )
    arena.save_variants(path, variants)
    ledger = ResearchLedger(ledger_dir(cfg))
    if record_ledger:
        for var in variants:
            if var.name != "control":
                h = Hypothesis(f"loop_{var.name}", "1", "day", var.key(), u.id)
                ledger.record_hypothesis(h, run_id=f"d53-{var.created}", source="kite",
                                         period_start=date.fromisoformat(var.created), period_end=last_day)
    k = ledger.distinct_hypotheses()

    # 2. the Nifty vs its 200-day average, for the market filters
    m = store.read(cfg.settings.market_symbol, "day", date(2009, 1, 1), last_day)
    mc = m.set_index(m["ts"].dt.tz_convert(IST).dt.date)["close"].astype(float)
    mc = mc[~mc.index.duplicated(keep="last")]
    sma = mc.rolling(200, min_periods=200).mean()
    up_map = (mc > sma).where(sma.notna())

    def market_up(d: date) -> bool | None:
        x = up_map.get(d)
        return None if x is None or pd.isna(x) else bool(x)

    # 3. forward: every variant on new days only; and the seen research years for expectations
    first = min(date.fromisoformat(x.created) for x in variants)
    fwd, past = [], []
    for sym in symbols:
        ss = [st for st in u.stints if st.kite_symbol == sym]
        d = store.read(sym, "day", date(2009, 1, 1), last_day)
        if d.empty:
            continue
        sc = d.set_index(d["ts"].dt.tz_convert(IST).dt.date)["close"].astype(float)
        sc = sc[~sc.index.duplicated(keep="last")]
        ssma = sc.rolling(200, min_periods=200).mean()
        sup_map = (sc > ssma).where(ssma.notna())

        def stock_up(day_val: date, smap: pd.Series = sup_map) -> bool | None:
            x = smap.get(day_val)
            return None if x is None or pd.isna(x) else bool(x)

        fwd += [r for r in arena.scan(d, sym, cfg, first, variants, market_up, stock_up=stock_up)
                if any(st.covers(r["confirmed"]) for st in ss)]
        d_old = d[d["ts"].dt.tz_convert(IST).dt.date <= RESEARCH_END]
        past += [r for r in arena.scan(d_old, sym, cfg, date(2016, 1, 1), variants, market_up,
                                       stock_up=stock_up)
                 if any(st.covers(r["confirmed"]) for st in ss)]
    trades = arena.counted(pd.DataFrame(fwd), variants)
    sb = arena.scoreboard(trades, variants, k, v.bootstrap_resamples, v.bootstrap_seed)
    for row in sb.itertuples():
        if row.status == "owner review":
            var = next((x for x in variants if x.name == row.variant), None)
            if var is not None:
                h = Hypothesis(f"loop_{var.name}", "1", "day", var.key(), u.id)
                ledger.record_hypothesis(h, run_id=f"d53-{var.created}", source="kite",
                                         period_start=date.fromisoformat(var.created), period_end=last_day)
    k = ledger.distinct_hypotheses()
    sb = arena.scoreboard(trades, variants, k, v.bootstrap_resamples, v.bootstrap_seed)
    pst = pd.DataFrame(past)
    pst = pst[pst["status"] == "closed"]
    seen = pst.groupby("variant")["net_r"].agg(n="count", mean="mean", win=lambda s: (s > 0).mean())
    root.mkdir(parents=True, exist_ok=True)
    if len(trades):
        trades.to_parquet(root / "trades.parquet", index=False)
    sb.to_parquet(root / "scoreboard.parquet", index=False)

    lines = [f"Closed loop (D53): {len(variants)} variants, data through {last_day}, Bonferroni k={k}", "",
             "| variant | from | why it exists | seen 2016-26: trades / win / mean R "
             "| new days: closed / open | win | mean R | vs control | status |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in sb.itertuples():
        s = seen.loc[r.variant] if r.variant in seen.index else None
        seen_txt = f"{int(s['n'])} / {s['win']:.0%} / {s['mean']:+.3f}" if s is not None else "-"
        win = "-" if r.closed == 0 else f"{r.win_rate:.0%}"
        mean = "-" if r.closed == 0 else f"{r.mean_r:+.3f}"
        vs = "-" if pd.isna(r.vs_control) else f"{r.vs_control:+.3f}"
        lines.append(f"| {r.variant} | {r.created} | {r.origin} | {seen_txt} | {r.closed} / {r.open} | "
                     f"{win} | {mean} | {vs} | {r.status} |")
    lines += ["", "Seen 2016-26 columns are research years already studied: expectations, not evidence. "
              f"Only the new-day columns count; a variant is judged at {arena.JUDGE_AT} closed trades."]
    pend = trades[trades["status"] == "pending"] if len(trades) else trades
    if len(pend):
        lines += ["", "Paper entries at the next open (stop = swing low; skip if the open is not above the "
                  "variant's stop rule):"]
        for (sym, stop), g in pend.groupby(["symbol", "stop"]):
            lines.append(f"- {sym}: stop {stop:.2f}, variants {', '.join(sorted(g['variant']))}")
    body = "\n".join(lines)
    typer.echo(body)
    if write:
        fpath = Path(cfg.config_dir).parent / "docs" / "FINDINGS.md"
        text = fpath.read_text(encoding="utf-8")
        if ARENA_START not in text:
            text = text.rstrip("\n") + f"\n\n## Closed loop scoreboard\n\n{ARENA_START}\n{ARENA_END}\n"
        head, rest = text.split(ARENA_START, 1)
        _, tail = rest.split(ARENA_END, 1)
        fpath.write_text(f"{head}{ARENA_START}\n{body}\n{ARENA_END}{tail}", encoding="utf-8", newline="\n")
        typer.echo(f"\nupdated {fpath.resolve()}")


@app.command("discover")
def discover(
    source: Annotated[str, typer.Option(help="events | patterns")] = "events",
    detector: Annotated[str, typer.Option(help="Filter to one detector (events only) or 'all'")] = "all",
    timeframe: Annotated[str, typer.Option(help="Filter to one timeframe (e.g. 5minute, 15minute) or 'all'")]
    = "all",
    side: Annotated[str, typer.Option(help="LONG | SHORT | all")] = "all",
    method: Annotated[str, typer.Option(help="rules | linear | both")] = "both",
    top_frac: Annotated[float, typer.Option(help="Top predicted fraction for linear model")] = 0.25,
    min_train: Annotated[int, typer.Option(help="Minimum training rows for a rule")] = 100,
    config_dir: ConfigDir = None,
) -> None:
    """Walk-forward feature/rule discovery and MFE exit diagnostics (zero holdout leakage)."""
    cfg = load_config(config_dir)
    holdout_start = cfg.settings.validation.holdout_start
    data_dir = runtime_paths().data_dir
    if source == "events":
        df = read_events(data_dir / "events")
        if df.empty:
            typer.echo("error: no events built yet; run `trademind events build` first", err=True)
            raise typer.Exit(2)
        if detector != "all":
            df = df[df["detector"] == detector]
        if timeframe != "all":
            df = df[df["timeframe"] == timeframe]
        embargo = 5
    elif source == "patterns":
        p = data_dir / "patterns" / "words_4.parquet"
        if not p.exists():
            typer.echo("error: run `trademind patterns count` first", err=True)
            raise typer.Exit(2)
        df = pd.read_parquet(p)
        df = df.assign(market_up=_market_above_sma(cfg, df["confirmed"], 200))
        embargo = 45
    else:
        raise typer.BadParameter("source must be 'events' or 'patterns'")
    if side != "all":
        df = df[df["side"] == side.upper()]
    prof = exit_profile(df)
    typer.echo(
        f"Dataset ({source}, {len(df)} rows, {prof.get('n', 0)} labelled): "
        f"win={prof.get('win_rate', float('nan')):.1%}, "
        f"gross={prof.get('gross_r', float('nan')):+.3f}R, "
        f"cost={prof.get('cost_r', float('nan')):.3f}R, "
        f"net={prof.get('net_r', float('nan')):+.3f}R"
    )
    if "reach_1.0r" in prof:
        typer.echo(
            f"Excursions: reach +0.5R={prof['reach_0.5r']:.0%}, +1R={prof['reach_1.0r']:.0%}, "
            f"+1.5R={prof['reach_1.5r']:.0%}, +2R={prof['reach_2.0r']:.0%} | "
            f"trap={prof['trap_rate']:.0%}, giveback={prof['giveback_rate']:.0%}, "
            f"be1_floor={prof['be1_floor_r']:+.3f}R"
        )
    if method in ("rules", "both"):
        rep = walk_forward_rules(df, holdout_start, embargo_days=embargo, min_train=min_train)
        typer.echo("\n" + format_discovery(rep))
    if method in ("linear", "both"):
        rep = walk_forward_linear(
            df, holdout_start, embargo_days=embargo, min_train=max(min_train, 200), top_frac=top_frac
        )
        typer.echo("\n" + format_discovery(rep))


@app.command("audit-entry")
def audit_entry(
    source: Annotated[str, typer.Option(help="journal | events | patterns")] = "journal",
    run_id: Annotated[str | None, typer.Option(help="Journal run id (default: latest done run)")] = None,
    side: Annotated[str, typer.Option(help="LONG | SHORT | all")] = "all",
    group_by: Annotated[str | None, typer.Option(help="Group column (e.g. instance_id, detector, side)")]
    = None,
    barrier_bps: Annotated[float, typer.Option(help="Symmetric intraday barrier in bps")] = 50.0,
    atr_mult: Annotated[float, typer.Option(help="Symmetric daily barrier in ATR14 multiples")] = 1.0,
    config_dir: ConfigDir = None,
) -> None:
    """Measure raw entry-point directional edge independent of target/stop rules."""
    cfg = load_config(config_dir)
    holdout_start = cfg.settings.validation.holdout_start
    store = ParquetStore(runtime_paths().bars_dir)
    data_dir = runtime_paths().data_dir
    if source == "journal":
        j = Journal(runtime_paths().database_url)
        rid = run_id
        if rid is None:
            runs = j.read_runs(20)
            ok = runs[(runs["status"] == "done") & (runs["source"] != "synthetic")]
            if ok.empty:
                typer.echo("error: no finished non-synthetic journal runs found", err=True)
                raise typer.Exit(2)
            rid = str(ok.iloc[0]["run_id"])
        df = j.read_trades(rid)
        if side != "all":
            df = df[df["side"] == side.upper()]
        out = audit_intraday_entries(
            df, store, holdout_start, group_col=group_by or "instance_id", barrier_bps=barrier_bps
        )
    elif source == "events":
        df = read_events(data_dir / "events")
        if df.empty:
            typer.echo("error: no events built yet; run `trademind events build` first", err=True)
            raise typer.Exit(2)
        if side != "all":
            df = df[df["side"] == side.upper()]
        out = audit_intraday_entries(
            df, store, holdout_start, group_col=group_by or "detector", barrier_bps=barrier_bps
        )
    elif source == "patterns":
        p = data_dir / "patterns" / "words_4.parquet"
        if not p.exists():
            typer.echo("error: run `trademind patterns count` first", err=True)
            raise typer.Exit(2)
        df = pd.read_parquet(p)
        if side != "all":
            df = df[df["side"] == side.upper()]
        out = audit_daily_entries(
            df, store, holdout_start, group_col=group_by or "side", atr_mult=atr_mult
        )
    else:
        raise typer.BadParameter("source must be 'journal', 'events', or 'patterns'")
    if out.empty:
        typer.echo("no matching entries with stored bars")
        return
    typer.echo(out.round(3).to_string(index=False))


@app.command("pairs")
def pairs_backtest(
    start: Annotated[str, typer.Option(help="Start date, YYYY-MM-DD")] = "2010-01-01",
    end: Annotated[str, typer.Option(help="End date, YYYY-MM-DD (before holdout_start)")] = "2026-04-30",
    source: Annotated[str, typer.Option(help="parquet | csv")] = "parquet",
    csv_root: Annotated[Path | None, typer.Option(help="Folder of <SYMBOL>.csv when --source csv")] = None,
    lookback: Annotated[int, typer.Option(help="Rolling OLS & Z-score window in trading days")] = 60,
    z_entry: Annotated[float, typer.Option(help="Spread Z-score entry threshold")] = 2.2,
    z_exit: Annotated[float, typer.Option(help="Spread Z-score mean-reversion exit")] = 0.0,
    z_stop: Annotated[float, typer.Option(help="Spread Z-score stop threshold")] = 3.2,
    min_corr: Annotated[float, typer.Option(help="Minimum trailing return correlation")] = 0.60,
    max_ar1_phi: Annotated[float, typer.Option(help="Maximum lag-1 spread autocorrelation")] = 0.95,
    max_hold_days: Annotated[int, typer.Option(help="Max holding sessions per pair trade")] = 20,
    capital_per_leg: Annotated[float, typer.Option(help="Notional capital per leg in Rs.")] = 100_000.0,
    segment: Annotated[Segment, typer.Option(help="FUT | EQ_INTRADAY | EQ_DELIVERY")] = Segment.FUT,
    data_split: Annotated[str, typer.Option(help="research | holdout | forward")] = "research",
    config_dir: ConfigDir = None,
) -> None:
    """Varsity Module 10 statistical pair trading backtest on daily NSE sector pairs."""
    cfg = load_config(config_dir)
    src = _day_source(source, csv_root)
    pair_cfg = PairConfig(
        lookback=lookback,
        z_entry=z_entry,
        z_exit=z_exit,
        z_stop=z_stop,
        min_corr=min_corr,
        max_ar1_phi=max_ar1_phi,
        max_hold_days=max_hold_days,
        capital_per_leg=capital_per_leg,
        segment=segment,
    )
    try:
        trades = run_pairs_backtest(
            cfg,
            src,
            _date(start),
            _date(end),
            data_split=data_split,
            pairs=DEFAULT_SECTOR_PAIRS,
            pair_cfg=pair_cfg,
        )
    except TrademindError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(format_pairs_report(trades))


@app.command("scan")
def scan_eod(
    day: Annotated[str | None, typer.Option(help="Scan as of YYYY-MM-DD (default: today)")] = None,
    universe: Annotated[str | None, typer.Option(help="Optional membership file under config/")] = (
        "universe/nifty100.csv"
    ),
    source: Annotated[str, typer.Option(help="parquet | csv | kite")] = "parquet",
    csv_root: Annotated[Path | None, typer.Option(help="Folder of <SYMBOL>.csv when --source csv")] = None,
    config_dir: ConfigDir = None,
) -> None:
    """Scan latest daily close across Varsity swing strategies and sector pairs."""
    cfg = load_config(config_dir)
    target_day = _date(day) if day else _now().date()
    uni = universe if (universe is None or (Path(cfg.config_dir) / universe).exists()) else None
    rep = scan_daily_opportunities(
        cfg,
        _day_source(source, csv_root),
        target_day,
        universe_name=uni,
    )
    typer.echo(format_scan_report(rep))


@options_app.command("varsity")
def options_varsity(
    strategy: Annotated[
        str,
        typer.Option(help="all | debit_spread_trend | long_option_trend"),
    ] = "all",
    start: Annotated[str, typer.Option(help="Start date, YYYY-MM-DD")] = "2016-01-01",
    end: Annotated[str, typer.Option(help="End date, YYYY-MM-DD (before holdout_start)")] = "2026-04-30",
    symbols: Annotated[str, typer.Option(help="Comma list: NIFTY,BANKNIFTY")] = "NIFTY,BANKNIFTY",
    min_dte: Annotated[int, typer.Option(help="Minimum days to expiry at entry")] = 8,
    max_dte: Annotated[int, typer.Option(help="Maximum days to expiry at entry")] = 35,
    spread_width_pct: Annotated[float, typer.Option(help="OTM short strike width for spreads")] = 0.015,
    stop_loss_pct: Annotated[float, typer.Option(help="Stop loss fraction of premium paid")] = 0.50,
    target_pct: Annotated[float | None, typer.Option(help="Optional profit target fraction")] = None,
    data_split: Annotated[str, typer.Option(help="research | holdout | forward")] = "research",
    config_dir: ConfigDir = None,
) -> None:
    """Varsity Module 5 & 6 index option buying and debit spread backtest on bhavcopy data."""
    cfg = load_config(config_dir)
    paths = runtime_paths()
    opt_path = paths.data_dir / "fo" / "index_options.parquet"
    if not opt_path.exists():
        typer.echo(f"error: {opt_path} not found; run `trademind data fo-options` first", err=True)
        raise typer.Exit(2)
    opts_df = pd.read_parquet(opt_path)
    day_src = ParquetStore(paths.bars_dir)
    sym_tuple = tuple(s.strip().upper() for s in symbols.split(",") if s.strip())
    chosen = OPTION_STRATEGIES if strategy == "all" else (strategy,)
    for strat_name in chosen:
        if strat_name not in OPTION_STRATEGIES:
            raise typer.BadParameter(f"unknown option strategy {strat_name!r}")
        ocfg = OptionBacktestConfig(
            strategy=strat_name,
            min_dte=min_dte,
            max_dte=max_dte,
            spread_width_pct=spread_width_pct,
            stop_loss_pct=stop_loss_pct,
            target_pct=target_pct,
        )
        try:
            trades = run_options_backtest(
                cfg,
                day_src,
                opts_df,
                _date(start),
                _date(end),
                data_split=data_split,
                opt_cfg=ocfg,
                symbols=sym_tuple,
            )
        except TrademindError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(2) from exc
        typer.echo(format_options_report(trades, label=strat_name))
        typer.echo("")


if __name__ == "__main__":
    app()
