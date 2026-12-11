"""Permanent record of everything: trades, dividends, withholding tax, fees, cash, expenses, decisions.

SQLite file at data/ledger.db (gitignored: back it up yourself, encrypted).
Every broker activity is stored with its raw JSON and the AUD/USD rate used,
so figures can be re-checked years later. Keep for at least 5 years after
lodging the return that reports the sale (ATO record-keeping rule).
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from .config import LEDGER_DB, ensure_dirs
from .fx import FxRates

SYD = ZoneInfo("Australia/Sydney")

SCHEMA = """
CREATE TABLE IF NOT EXISTS trades (
    id TEXT PRIMARY KEY, mode TEXT, broker TEXT,
    executed_at_utc TEXT, trade_date_au TEXT,
    symbol TEXT, side TEXT, qty REAL, price_usd REAL, fees_usd REAL DEFAULT 0,
    order_id TEXT, aud_per_usd REAL, fx_date TEXT, fx_source TEXT, raw_json TEXT
);
CREATE TABLE IF NOT EXISTS income (
    id TEXT PRIMARY KEY, mode TEXT, broker TEXT, date TEXT, symbol TEXT,
    kind TEXT,              -- dividend | withholding | fee
    amount_usd REAL,        -- negative for withholding/fees
    aud_per_usd REAL, fx_date TEXT, fx_source TEXT, description TEXT, raw_json TEXT
);
CREATE TABLE IF NOT EXISTS cash_movements (
    id TEXT PRIMARY KEY, mode TEXT, date TEXT,
    kind TEXT,              -- deposit | withdrawal | transfer
    amount_usd REAL, amount_aud REAL,
    aud_per_usd REAL, fx_date TEXT, fx_source TEXT, note TEXT, raw_json TEXT
);
CREATE TABLE IF NOT EXISTS expenses (
    id TEXT PRIMARY KEY, date TEXT, description TEXT, category TEXT,
    amount_aud REAL, receipt_ref TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, mode TEXT, created_at_utc TEXT,
    strategy TEXT, model_trained_at TEXT, git_commit TEXT, details_json TEXT
);
"""

INCOME_KIND = {"DIV": "dividend", "DIVTXEX": "dividend", "DIVNRA": "withholding",
               "DIVFT": "withholding", "FEE": "fee"}
CASH_KIND = {"CSD": "deposit", "CSW": "withdrawal", "TRANS": "transfer"}


class Ledger:
    def __init__(self, path=LEDGER_DB):
        ensure_dirs()
        self.con = sqlite3.connect(path)
        self.con.executescript(SCHEMA)

    # ---------- writes ----------
    def add_trade(self, *, id, mode, broker, executed_at_utc: datetime, symbol, side, qty, price_usd,
                  fees_usd=0.0, order_id="", fx: FxRates, raw=None) -> None:
        d_au = executed_at_utc.astimezone(SYD).date()
        rate, rdate, src = fx.lookup(d_au)
        self.con.execute(
            "INSERT OR IGNORE INTO trades VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (id, mode, broker, executed_at_utc.isoformat(), d_au.isoformat(), symbol, side,
             float(qty), float(price_usd), float(fees_usd), order_id, rate, rdate.isoformat(), src,
             json.dumps(raw or {})),
        )

    def add_income(self, *, id, mode, broker, day: date, symbol, kind, amount_usd, fx: FxRates,
                   description="", raw=None) -> None:
        rate, rdate, src = fx.lookup(day)
        self.con.execute(
            "INSERT OR IGNORE INTO income VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (id, mode, broker, day.isoformat(), symbol, kind, float(amount_usd), rate,
             rdate.isoformat(), src, description, json.dumps(raw or {})),
        )

    def add_cash(self, *, mode, day: date, kind, amount_usd=None, amount_aud=None, fx: FxRates | None = None,
                 note="", id=None, raw=None) -> None:
        rate = rdate = src = None
        if fx is not None:
            rate, rd, src = fx.lookup(day)
            rdate = rd.isoformat()
            if amount_aud is None and amount_usd is not None:
                amount_aud = amount_usd * rate
        self.con.execute(
            "INSERT OR IGNORE INTO cash_movements VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (id or f"manual-{uuid.uuid4()}", mode, day.isoformat(), kind, amount_usd, amount_aud,
             rate, rdate, src, note, json.dumps(raw or {})),
        )

    def add_expense(self, day: date, description: str, category: str, amount_aud: float, receipt_ref: str = "") -> None:
        self.con.execute("INSERT INTO expenses VALUES (?,?,?,?,?,?)",
                         (f"exp-{uuid.uuid4()}", day.isoformat(), description, category, float(amount_aud), receipt_ref))

    def add_decision(self, mode, strategy, model_trained_at, git_commit, details: dict) -> None:
        self.con.execute(
            "INSERT INTO decisions (mode, created_at_utc, strategy, model_trained_at, git_commit, details_json)"
            " VALUES (?,?,?,?,?,?)",
            (mode, datetime.now(timezone.utc).isoformat(timespec="seconds"), strategy, model_trained_at,
             git_commit, json.dumps(details, default=str)),
        )

    def commit(self) -> None:
        self.con.commit()

    # ---------- broker sync ----------
    def sync_alpaca(self, activities: list[dict], mode: str, fx: FxRates) -> int:
        before = self.con.total_changes
        for a in activities:
            t = a.get("activity_type")
            if t == "FILL":
                self.add_trade(
                    id=a["id"], mode=mode, broker="alpaca",
                    executed_at_utc=datetime.fromisoformat(a["transaction_time"].replace("Z", "+00:00")),
                    symbol=a["symbol"], side="buy" if a["side"] == "buy" else "sell",
                    qty=float(a["qty"]), price_usd=float(a["price"]), order_id=a.get("order_id", ""),
                    fx=fx, raw=a,
                )
            elif t in INCOME_KIND:
                self.add_income(
                    id=a["id"], mode=mode, broker="alpaca", day=date.fromisoformat(a["date"][:10]),
                    symbol=a.get("symbol", ""), kind=INCOME_KIND[t], amount_usd=float(a["net_amount"]),
                    fx=fx, description=a.get("description", t), raw=a,
                )
            elif t in CASH_KIND:
                self.add_cash(
                    mode=mode, day=date.fromisoformat(a["date"][:10]), kind=CASH_KIND[t],
                    amount_usd=float(a["net_amount"]), fx=fx, note=a.get("description", ""),
                    id=a["id"], raw=a,
                )
        self.commit()
        return self.con.total_changes - before

    # ---------- reads ----------
    def df(self, table: str, mode: str | None = None) -> pd.DataFrame:
        if mode and table in ("trades", "income", "cash_movements", "decisions"):
            return pd.read_sql_query(f"SELECT * FROM {table} WHERE mode = ?", self.con, params=(mode,))
        return pd.read_sql_query(f"SELECT * FROM {table}", self.con)
