"""Kite WebSocket for the recorder: raw MODE_FULL ticks (depth, OI, book totals kept), with
instruments added during the day. Read-only market data, like `execution.kite_stream`."""

from __future__ import annotations

import threading
from collections.abc import Callable

import pandas as pd

from trademind.services.execution.kite_stream import KiteTickStream


class RawTickStream(KiteTickStream):
    def __init__(
        self,
        api_key: str,
        access_token: str,
        token_to_symbol: dict[int, str],
        on_raw: Callable[[list[dict], pd.Timestamp], None],
        now: Callable[[], pd.Timestamp],
    ) -> None:
        super().__init__(api_key, access_token, token_to_symbol, on_ticks=lambda _t: None, now=now)
        self.on_raw = on_raw
        self._lock = threading.Lock()
        self._connected = False

    def _on_connect(self, ws, response) -> None:  # noqa: ANN001
        with self._lock:
            super()._on_connect(ws, response)  # subscribes every token known so far, in full mode
            self._connected = True

    def _on_ticks(self, ws, ticks: list[dict]) -> None:  # noqa: ANN001
        if ticks:
            self.on_raw(ticks, self.now())

    def add_tokens(self, new: dict[int, str]) -> None:
        """Subscribe more instruments now; a reconnect re-subscribes them with the rest."""
        with self._lock:
            fresh = [t for t in new if t not in self.token_to_symbol]
            self.token_to_symbol.update(new)
            if fresh and self._connected and self._ws is not None:
                self._ws.subscribe(fresh)
                self._ws.set_mode(self._ws.MODE_FULL, fresh)
