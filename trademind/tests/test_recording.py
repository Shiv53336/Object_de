"""T28: live recorder (delta estimate, minute summaries, depth snapshots, saving, instruments)."""

from __future__ import annotations

import json
from datetime import date

import pandas as pd

from trademind.services.recording.delta import DeltaState, classify
from trademind.services.recording.recorder import Inst, Recorder, append_parquet
from trademind.services.recording.select import (
    base_instruments,
    needs_recenter,
    option_instruments,
    strike_step,
)
from trademind.shared.clock import IST

T0 = pd.Timestamp("2026-12-02 09:15:00", tz=IST)


# ---- delta ---------------------------------------------------------------------------------


def test_delta_quote_tick_carry_and_unknown() -> None:
    st = DeltaState()
    first = classify(st, 100.0, 1000, 99.9, 100.1)
    assert (first.new_volume, first.side, first.how) == (0, None, "unknown")  # no previous volume
    c = classify(st, 100.1, 1100, 100.0, 100.2)  # at the previous ask
    assert (c.new_volume, c.side, c.how) == (100, "buy", "quote")
    c = classify(st, 100.0, 1150, 99.95, 100.1)  # at the previous bid
    assert (c.side, c.how) == ("sell", "quote")
    c = classify(st, 100.02, 1170, 99.9, 100.2)  # mid-quote, price up
    assert (c.side, c.how) == ("buy", "tick")
    c = classify(st, 100.02, 1180, 99.9, 100.2)  # unchanged: carry
    assert (c.new_volume, c.side, c.how) == (10, "buy", "carry")
    c = classify(st, 100.02, 1180, 99.9, 100.2)  # no new volume
    assert (c.new_volume, c.how) == (0, "none")
    c = classify(st, 100.0, 50, 99.9, 100.2)  # volume went back: reset
    assert c.new_volume == 0


# ---- recorder ------------------------------------------------------------------------------


def tick(token, ts, price, vol, bid=None, ask=None, tbq=None, tsq=None, oi=None):
    t = {
        "instrument_token": token,
        "last_price": price,
        "volume_traded": vol,
        "exchange_timestamp": ts.tz_convert(IST).tz_localize(None).to_pydatetime(),
        "total_buy_quantity": tbq,
        "total_sell_quantity": tsq,
    }
    if bid is not None:
        t["depth"] = {
            "buy": [{"price": bid - 0.05 * k, "quantity": 100 * (k + 1), "orders": k + 1} for k in range(5)],
            "sell": [{"price": ask + 0.05 * k, "quantity": 90 * (k + 1), "orders": k + 2} for k in range(5)],
        }
    if oi is not None:
        t["oi"] = oi
    return t


INSTS = {
    1: Inst("AAA", "stock"),
    2: Inst("NIFTY26D0124000CE", "opt", "NIFTY", "2026-12-08", 24000.0, "CE"),
    3: Inst("NIFTY 50", "index", "NIFTY"),
}


def test_minute_summary_and_partial_first_minute(tmp_path) -> None:
    r = Recorder(dict(INSTS), tmp_path)
    s = pd.Timedelta(seconds=1)
    r.on_ticks([tick(1, T0, 100.0, 1000, 99.9, 100.1, 5000, 4000)], T0)
    r.on_ticks([tick(1, T0 + 2 * s, 100.1, 1100, 100.0, 100.2, 5200, 3800)], T0 + 2 * s)
    r.on_ticks([tick(1, T0 + 4 * s, 100.0, 1160, 99.95, 100.1, 5100, 3900)], T0 + 4 * s)
    r.on_ticks([tick(1, T0 + 61 * s, 100.3, 1200, 100.2, 100.4, 5000, 4000)], T0 + 61 * s)
    r.finish(T0 + 70 * s)
    df = pd.read_parquet(tmp_path / "stocks_1m.parquet")
    a, b = df.iloc[0], df.iloc[1]
    assert (a["open"], a["high"], a["low"], a["close"]) == (100.0, 100.1, 100.0, 100.0)
    assert (a["volume"], a["buy_volume"], a["sell_volume"], a["by_quote"]) == (160, 100, 60, 160)
    assert a["partial"] and not b["partial"]
    assert a["tbq_last"] == 5100 and a["tbq_mean"] == (5000 + 5200 + 5100) / 3
    assert b["buy_volume"] == 40 and b["minute"] == T0 + pd.Timedelta(minutes=1)
    meta = json.loads((tmp_path / "meta.json").read_text(encoding="utf-8"))
    assert meta["ticks"] == 4 and meta["instruments"]["stock"] == 1


def test_options_and_index_rows(tmp_path) -> None:
    r = Recorder(dict(INSTS), tmp_path)
    r.on_ticks([tick(2, T0, 120.0, 5000, 119.5, 120.5, oi=1_000_000), tick(3, T0, 24010.0, None)], T0)
    r.finish(T0 + pd.Timedelta(seconds=30))
    o = pd.read_parquet(tmp_path / "options_1m.parquet").iloc[0]
    assert (o["strike"], o["opt"], o["oi"], o["underlying"]) == (24000.0, "CE", 1_000_000, "NIFTY")
    i = pd.read_parquet(tmp_path / "index_1m.parquet").iloc[0]
    assert i["symbol"] == "NIFTY 50" and i["close"] == 24010.0


def test_flush_writes_only_completed_minutes_and_restart_appends(tmp_path) -> None:
    s = pd.Timedelta(seconds=1)
    r = Recorder(dict(INSTS), tmp_path)
    r.clock(T0)
    for k in range(0, 360, 20):  # 6 minutes of ticks
        ts = T0 + k * s
        r.on_ticks([tick(1, ts, 100 + k / 100, 1000 + k, 99.9, 100.1)], ts)
    r.clock(T0 + 300 * s)  # 5 minutes on: flush minutes < 09:20
    first = pd.read_parquet(tmp_path / "stocks_1m.parquet")
    assert list(first["minute"].dt.strftime("%H:%M")) == ["09:15", "09:16", "09:17", "09:18", "09:19"]
    r2 = Recorder(dict(INSTS), tmp_path)  # a restart in the same minute
    ts = T0 + 330 * s
    r2.on_ticks([tick(1, ts, 101.0, 1400, 100.9, 101.1)], ts)
    r2.finish(T0 + 340 * s)
    df = pd.read_parquet(tmp_path / "stocks_1m.parquet")
    assert df["minute"].is_unique and len(df) == 6
    assert df.iloc[-1]["partial"]  # 09:20 after the restart is incomplete


def test_depth_snapshots_every_10_seconds_and_stale(tmp_path) -> None:
    s = pd.Timedelta(seconds=1)
    r = Recorder(dict(INSTS), tmp_path)
    r.clock(T0)
    r.on_ticks([tick(1, T0 + s, 100.0, 1000, 99.9, 100.1, 5000, 4000)], T0 + s)
    r.clock(T0 + 25 * s)
    r.clock(T0 + 45 * s)
    r.finish(T0 + 46 * s)
    d = pd.read_parquet(tmp_path / "depth_10s.parquet")
    assert list(d["ts"].dt.strftime("%H:%M:%S")) == ["09:15:10", "09:15:20", "09:15:30", "09:15:40"]
    assert list(d["stale"]) == [False, False, False, True]  # the 09:15:01 tick is 39 s old at :40
    assert (d.iloc[0]["b1_p"], d.iloc[0]["a5_q"], d.iloc[0]["b3_n"]) == (99.9, 450, 3)


def test_stall_is_logged_and_closed(tmp_path) -> None:
    s = pd.Timedelta(seconds=1)
    r = Recorder(dict(INSTS), tmp_path)
    r.on_ticks([tick(1, T0, 100.0, 1000)], T0)
    r.clock(T0 + 40 * s)  # 40 s without ticks: stalled
    r.on_ticks([tick(1, T0 + 50 * s, 100.0, 1010)], T0 + 50 * s)
    r.clock(T0 + 51 * s)
    (stall,) = r.meta["stalls"]
    assert stall["from"].startswith("2026-12-02T09:15:00") and stall["to"] is not None


def test_append_parquet_newest_row_wins(tmp_path) -> None:
    p = tmp_path / "x.parquet"
    append_parquet(
        p, pd.DataFrame({"symbol": ["A", "B"], "minute": [1, 1], "v": [1, 2]}), ["symbol", "minute"]
    )
    n = append_parquet(p, pd.DataFrame({"symbol": ["A"], "minute": [1], "v": [9]}), ["symbol", "minute"])
    df = pd.read_parquet(p)
    assert n == 2 and df.set_index("symbol")["v"].to_dict() == {"A": 9, "B": 2}
    assert not list(tmp_path.glob("*.tmp-*"))


# ---- instruments ---------------------------------------------------------------------------


def dump() -> pd.DataFrame:
    rows = [
        {
            "instrument_token": 10,
            "tradingsymbol": "AAA",
            "name": "AAA",
            "expiry": None,
            "strike": 0,
            "instrument_type": "EQ",
            "exchange": "NSE",
        },
        {
            "instrument_token": 11,
            "tradingsymbol": "BBB",
            "name": "BBB",
            "expiry": None,
            "strike": 0,
            "instrument_type": "EQ",
            "exchange": "NSE",
        },
        {
            "instrument_token": 20,
            "tradingsymbol": "NIFTY 50",
            "name": "",
            "expiry": None,
            "strike": 0,
            "instrument_type": "EQ",
            "exchange": "NSE",
        },
        {
            "instrument_token": 30,
            "tradingsymbol": "AAA26DECFUT",
            "name": "AAA",
            "expiry": "2026-12-29",
            "strike": 0,
            "instrument_type": "FUT",
            "exchange": "NFO",
        },
        {
            "instrument_token": 31,
            "tradingsymbol": "NIFTY26DECFUT",
            "name": "NIFTY",
            "expiry": "2026-12-29",
            "strike": 0,
            "instrument_type": "FUT",
            "exchange": "NFO",
        },
        {
            "instrument_token": 32,
            "tradingsymbol": "NIFTY26NOVFUT",
            "name": "NIFTY",
            "expiry": "2026-11-24",
            "strike": 0,
            "instrument_type": "FUT",
            "exchange": "NFO",
        },
    ]
    tok = 100
    for exp in ("2026-12-08", "2026-12-15", "2026-12-22"):
        for k in range(60):
            for typ in ("CE", "PE"):
                tok += 1
                rows.append(
                    {
                        "instrument_token": tok,
                        "tradingsymbol": f"N{exp}{k}{typ}",
                        "name": "NIFTY",
                        "expiry": exp,
                        "strike": 23000 + 50 * k,
                        "instrument_type": typ,
                        "exchange": "NFO",
                    }
                )
    return pd.DataFrame(rows)


def test_base_instruments_members_with_fno_indices_and_nearest_future() -> None:
    out = base_instruments(dump(), {"AAA", "BBB"}, date(2026, 12, 2))
    kinds = {i.symbol: i.kind for i in out.values()}
    assert kinds == {"AAA": "stock", "NIFTY 50": "index", "NIFTY26DECFUT": "fut"}  # BBB has no F&O


def test_option_strikes_around_spot_two_expiries() -> None:
    out = option_instruments(dump(), "NIFTY", 24012.0, date(2026, 12, 2), width=3)
    strikes = sorted({i.strike for i in out.values()})
    assert strikes == [23850, 23900, 23950, 24000, 24050, 24100, 24150]
    assert {i.expiry for i in out.values()} == {"2026-12-08", "2026-12-15"}
    assert len(out) == 7 * 2 * 2
    assert strike_step(dump(), "NIFTY", date(2026, 12, 2)) == 50
    assert not needs_recenter(24000, 24500, 50) and needs_recenter(24000, 24510, 50)


def test_no_order_methods_in_recording_code() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "src" / "trademind" / "services" / "recording"
    text = "".join(p.read_text(encoding="utf-8") for p in root.glob("*.py"))
    for word in ("place_order", "modify_order", "cancel_order", "exit_order"):
        assert word not in text
