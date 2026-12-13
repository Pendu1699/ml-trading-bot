"""Minimal Alpaca REST client (paper or live)."""
from __future__ import annotations

import os
import time

import requests

from .config import LIVE_CONFIRM_PHRASE, Settings

URLS = {"paper": "https://paper-api.alpaca.markets", "live": "https://api.alpaca.markets"}


def guard_mode(s: Settings) -> None:
    if s.mode not in URLS:
        raise SystemExit(f"TRADING_MODE must be 'paper' or 'live', got {s.mode!r}")
    if s.mode == "live" and os.getenv("LIVE_TRADING_CONFIRM") != LIVE_CONFIRM_PHRASE:
        raise SystemExit(
            "Refusing to trade REAL money: set LIVE_TRADING_CONFIRM in .env to "
            f"{LIVE_CONFIRM_PHRASE} once you have paper traded and accept the risk."
        )


class AlpacaBroker:
    def __init__(self, s: Settings):
        guard_mode(s)
        self.mode = s.mode
        prefix = "ALPACA_LIVE" if s.mode == "live" else "ALPACA_PAPER"
        key, secret = os.getenv(f"{prefix}_API_KEY"), os.getenv(f"{prefix}_API_SECRET")
        if not key or not secret:
            raise SystemExit(f"Missing {prefix}_API_KEY / {prefix}_API_SECRET in .env")
        self.base = URLS[s.mode]
        self.session = requests.Session()
        self.session.headers.update({"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})

    def _req(self, method: str, path: str, **kw):
        r = self.session.request(method, self.base + path, timeout=30, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"Alpaca {method} {path} -> {r.status_code}: {r.text}")
        return r.json() if r.text else None

    def account(self) -> dict:
        return self._req("GET", "/v2/account")

    def clock(self) -> dict:
        return self._req("GET", "/v2/clock")

    def open_orders(self) -> list[dict]:
        return self._req("GET", "/v2/orders", params={"status": "open", "limit": 500})

    def account_config(self) -> dict:
        return self._req("GET", "/v2/account/configurations")

    def make_cash_only(self) -> dict:
        """Turn off shorting and borrowing (margin) on the account itself."""
        return self._req("PATCH", "/v2/account/configurations",
                         json={"no_shorting": True, "max_margin_multiplier": "1"})

    def positions(self) -> dict[str, dict]:
        return {p["symbol"]: p for p in self._req("GET", "/v2/positions")}

    def submit_notional(self, symbol: str, side: str, notional: float) -> dict:
        return self._req("POST", "/v2/orders", json={
            "symbol": symbol, "side": side, "type": "market",
            "time_in_force": "day", "notional": f"{notional:.2f}",
        })

    def close_position(self, symbol: str) -> dict:
        return self._req("DELETE", f"/v2/positions/{symbol}")

    def get_order(self, order_id: str) -> dict:
        return self._req("GET", f"/v2/orders/{order_id}")

    def wait_for(self, order_ids: list[str], timeout: float = 60) -> None:
        end = time.time() + timeout
        pending = set(order_ids)
        while pending and time.time() < end:
            for oid in list(pending):
                if self.get_order(oid)["status"] in ("filled", "canceled", "rejected", "expired"):
                    pending.discard(oid)
            if pending:
                time.sleep(2)

    def activities(self, types: str = "FILL,DIV,DIVNRA,DIVFT,DIVTXEX,FEE,CSD,CSW,TRANS") -> list[dict]:
        """All account activities, oldest first (fills, dividends, withholding tax, fees, cash)."""
        out, token = [], None
        while True:
            params = {"activity_types": types, "direction": "asc", "page_size": 100}
            if token:
                params["page_token"] = token
            page = self._req("GET", "/v2/account/activities", params=params)
            if not page:
                return out
            out.extend(page)
            if len(page) < 100:
                return out
            token = page[-1]["id"]
