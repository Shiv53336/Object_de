from __future__ import annotations

import math
import re

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from trademind.api.main import create_app
from trademind.cli import app
from trademind.services.learning.metrics import compute_metrics, max_drawdown, scoreboard, to_markdown

# ---- metrics -------------------------------------------------------------------------------


def _trades() -> pd.DataFrame:
    rows = [  # r, net, gross, costs, exit_reason, mfe_r, target, target_hit_after_stop
        (2.0, 200, 210, 10, "TARGET", 2.1, 1.0, None),
        (-1.0, -100, -90, 10, "STOP", 0.2, 1.0, True),
        (-1.0, -100, -90, 10, "STOP", 0.8, 1.0, False),
        (0.5, 50, 60, 10, "SQUAREOFF", 1.0, None, None),
        (-1.0, -100, -90, 10, "STOP", 0.1, None, None),
        (3.0, 300, 310, 10, "TARGET", 3.0, 1.0, None),
    ]
    df = pd.DataFrame(rows, columns=["r_multiple", "net_pnl", "gross_pnl", "costs", "exit_reason",
                                     "mfe_r", "target", "target_hit_after_stop"])
    df["exit_ts"] = pd.date_range("2025-09-01", periods=6, freq="D", tz="Asia/Kolkata")
    df["trade_id"] = [f"t{i}" for i in range(6)]
    df["instance_id"] = ["a@5minute"] * 3 + ["b@5minute"] * 3
    df["context"] = [{"time_bucket": "open"}, {"time_bucket": "midday"}] * 3
    return df


def test_metrics_hand_built() -> None:
    m = compute_metrics(_trades(), min_trades=100)
    assert m["n_trades"] == 6 and m["insufficient_sample"]
    assert m["win_rate"] == pytest.approx(0.5)
    assert m["expectancy_r"] == pytest.approx(2.5 / 6)
    assert m["profit_factor"] == pytest.approx(550 / 300)
    assert m["max_drawdown_r"] == pytest.approx(2.5)  # 2,1,0,0.5,-0.5: peak 2 to -0.5
    assert m["avg_win_r"] == pytest.approx(5.5 / 3) and m["avg_loss_r"] == pytest.approx(-1.0)
    assert m["false_breakout_rate"] == pytest.approx(2 / 6)
    assert m["stopped_then_right_rate"] == pytest.approx(0.5)
    assert m["cost_share"] == pytest.approx(60 / 850)


def test_metrics_edge_cases() -> None:
    assert compute_metrics(_trades().iloc[:0], 100)["n_trades"] == 0
    wins = _trades().iloc[[0, 5]]
    assert math.isinf(compute_metrics(wins, 1)["profit_factor"])
    assert max_drawdown(pd.Series([-1.0, -1.0, 3.0]).to_numpy()) == 2.0


def test_scoreboard_grouping_and_markdown() -> None:
    board = scoreboard(_trades(), 100, by="time_bucket")
    assert list(board["instance_id"]) == ["a@5minute", "a@5minute", "b@5minute", "b@5minute"]
    md = to_markdown(board)
    assert "time_bucket" in md and "3*" not in md and "2*" in md


# ---- api -----------------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path) -> TestClient:
    return TestClient(
        create_app(
            f"sqlite:///{tmp_path / 'api.sqlite'}",
            api_token="secret",
            live_state_path=tmp_path / "live_state.json",
        )
    )


AUTH = {"Authorization": "Bearer secret"}


def test_health_is_public(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["db"] == "ok" and r.json()["mode"] == "PAPER"


def test_dashboard_page_is_static(client: TestClient) -> None:
    r = client.get("/dashboard")
    assert r.status_code == 200 and "TRADEMIND" in r.text and "Authorization" in r.text
    assert "Live Paper Market Monitor" in r.text and "Strategy-Wise" in r.text
    assert client.get("/", follow_redirects=False).headers["location"] == "/dashboard"


def test_live_endpoint_auth_snapshot_and_journal_fallback(tmp_path) -> None:
    from datetime import date

    from trademind.database.journal import Journal
    from trademind.services.execution.live_state import summarize_live_payload, write_live_snapshot
    from trademind.shared.enums import ExitReason, Side
    from trademind.shared.models import Trade

    db_url = f"sqlite:///{tmp_path / 'live.sqlite'}"
    state_file = tmp_path / "live_state.json"
    c = TestClient(create_app(db_url, api_token="secret", live_state_path=state_file))

    assert c.get("/live").status_code == 401
    idle = c.get("/live", headers=AUTH)
    assert idle.status_code == 200 and idle.json()["status"] == "idle"

    # Write an active live snapshot and confirm /live returns open MTM + strategy breakdown
    snap = summarize_live_payload(
        run_id="live-1",
        day=date(2026, 12, 3),
        status="running",
        source="live_stream",
        instances=["orb_momentum@5minute", "orb_momentum@15minute"],
        open_positions=[{
            "instance_id": "orb_momentum@5minute",
            "symbol": "INFY",
            "side": "LONG",
            "qty": 100,
            "entry_ts": "2026-12-03T09:35:00+05:30",
            "entry_price": 1500.0,
            "ltp": 1520.0,
            "stop": 1490.0,
            "target": 1520.0,
            "risk_per_unit": 10.0,
            "notional": 150000.0,
            "unrealized_pnl": 2000.0,
            "unrealized_r": 2.0,
        }],
        closed_trades=[{
            "trade_id": "t1",
            "instance_id": "orb_momentum@15minute",
            "symbol": "LT",
            "side": "SHORT",
            "qty": 50,
            "entry_ts": "2026-12-03T09:35:00+05:30",
            "exit_ts": "2026-12-03T10:15:00+05:30",
            "entry_price": 4000.0,
            "exit_price": 3980.0,
            "exit_reason": "TARGET",
            "gross_pnl": 1000.0,
            "costs": 80.0,
            "net_pnl": 920.0,
            "r_multiple": 0.92,
            "stop": 4020.0,
            "target": 3960.0,
        }],
    )
    write_live_snapshot(state_file, snap)
    live_res = c.get("/live", headers=AUTH)
    assert live_res.status_code == 200
    body = live_res.json()
    assert body["totals"]["total_pnl"] == pytest.approx(2920.0)
    assert body["totals"]["unrealized_pnl"] == pytest.approx(2000.0)
    assert body["totals"]["realized_pnl"] == pytest.approx(920.0)
    assert len(body["strategy_summary"]) == 2

    # Remove live snapshot and verify fallback reads latest journal paper run cleanly
    state_file.unlink()
    j = Journal(db_url)
    rid = j.start_run(
        mode="paper",
        data_split="live",
        period_start=date(2026, 12, 2),
        period_end=date(2026, 12, 2),
        config_hash="cfg",
        source="kite-live",
        instances=["orb_momentum@5minute"],
    )
    j.log_trades([
        Trade(
            trade_id="jt1",
            run_id=rid,
            signal_id="s1",
            strategy_id="orb_momentum",
            strategy_version="1",
            timeframe="5minute",
            instance_id="orb_momentum@5minute",
            symbol="SBIN",
            side=Side.LONG,
            qty=100,
            signal_ts=pd.Timestamp("2026-12-02 09:30:00+05:30"),
            entry_ts=pd.Timestamp("2026-12-02 09:31:00+05:30"),
            entry_price=1000.0,
            exit_ts=pd.Timestamp("2026-12-02 10:00:00+05:30"),
            exit_price=1010.0,
            exit_reason=ExitReason.TARGET,
            stop=995.0,
            target=1010.0,
            risk_per_unit=5.0,
            gross_pnl=1000.0,
            costs=50.0,
            net_pnl=950.0,
            r_multiple=1.9,
            mfe_r=2.0,
            mae_r=0.0,
        )
    ])
    j.finish_run(rid, status="done", n_signals=1, n_trades=1, sessions=[date(2026, 12, 2)])
    j.engine.dispose()

    fb = c.get("/live", headers=AUTH).json()
    assert fb["source"] == "journal" and fb["run_id"] == rid
    assert fb["totals"]["realized_pnl"] == pytest.approx(950.0)
    assert fb["closed_trades"][0]["symbol"] == "SBIN"


def test_endpoints_need_token(client: TestClient, tmp_path) -> None:
    assert client.get("/runs").status_code == 401
    assert client.get("/runs", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/runs", headers=AUTH).json() == []
    assert client.get("/runs/nope/scoreboard", headers=AUTH).status_code == 404
    unset = TestClient(create_app(f"sqlite:///{tmp_path / 'x.sqlite'}", api_token=""))
    assert unset.get("/runs").status_code == 503


# ---- cli -----------------------------------------------------------------------------------


def test_cli_backtest_report_and_api_roundtrip(tmp_path) -> None:
    runner = CliRunner()
    r = runner.invoke(app, ["backtest", "--start", "2025-09-01", "--end", "2025-09-03",
                            "--instances", "orb_momentum@5minute,orb_momentum@15minute"])
    assert r.exit_code == 0, r.output
    run_id = re.search(r"run_id: (\w+)", r.output).group(1)
    assert "| instance_id |" in r.output
    r2 = runner.invoke(app, ["report", "--run-id", run_id, "--by", "time_bucket"])
    assert r2.exit_code == 0 and "time_bucket" in r2.output
    assert runner.invoke(app, ["runs"]).output.startswith(run_id)
    client = TestClient(create_app(api_token="secret"))
    assert client.get(f"/runs/{run_id}/scoreboard", headers=AUTH).status_code == 200


def test_cli_rejects_holdout_and_unknown_instance() -> None:
    runner = CliRunner()
    r = runner.invoke(app, ["backtest", "--start", "2026-05-01", "--end", "2026-05-05"])
    assert r.exit_code == 2 and "holdout" in r.output
    r = runner.invoke(app, ["backtest", "--start", "2025-09-01", "--end", "2025-09-02",
                            "--instances", "nope@5minute"])
    assert r.exit_code == 2 and "unknown or disabled" in r.output


def test_cli_strategies_and_version() -> None:
    runner = CliRunner()
    assert runner.invoke(app, ["version"]).output.strip() == "0.1.0"
    out = runner.invoke(app, ["strategies"]).output
    assert "orb_momentum@5minute" in out and "(not implemented)" not in out
