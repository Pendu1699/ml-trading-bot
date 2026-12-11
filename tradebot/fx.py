"""AUD/USD exchange rates from the Reserve Bank of Australia (ATO-accepted source).

RBA table F11.1 gives "A$1 = USD x" each business day (4pm Sydney).
For a transaction on date d we use the most recent RBA rate on or before d.
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta

import pandas as pd
import requests

from .config import FX_CACHE, ensure_dirs

RBA_URL = "https://www.rba.gov.au/statistics/tables/csv/f11.1-data.csv"
MAX_GAP_DAYS = 10


def parse_rba_csv(text: str) -> pd.Series:
    """Return Series date -> USD per 1 AUD."""
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    col = None
    data = {}
    for row in rows:
        if not row:
            continue
        if row[0] == "Series ID":
            col = row.index("FXRUSD")
            continue
        if col is None:
            continue
        try:
            d = datetime.strptime(row[0], "%d-%b-%Y").date()
        except ValueError:
            continue
        if len(row) > col and row[col].strip():
            data[d] = float(row[col])
    return pd.Series(data, name="usd_per_aud").sort_index()


class FxRates:
    def __init__(self, cache_path=FX_CACHE):
        self.cache_path = cache_path
        self.rates = pd.Series(dtype=float)
        self.source = {}
        if cache_path.exists():
            df = pd.read_csv(cache_path, parse_dates=["date"])
            self.rates = pd.Series(df["usd_per_aud"].values, index=df["date"].dt.date)
            self.source = dict(zip(df["date"].dt.date, df["source"]))
        self._refreshed = False

    def refresh(self) -> None:
        self._refreshed = True
        try:
            r = requests.get(RBA_URL, timeout=30)
            r.raise_for_status()
            new = parse_rba_csv(r.content.decode("utf-8-sig", errors="replace"))
            src = "RBA F11.1"
        except Exception as e:
            print(f"  RBA download failed ({e}); falling back to Yahoo AUDUSD=X")
            import yfinance as yf
            h = yf.Ticker("AUDUSD=X").history(period="5y")
            new = pd.Series(h["Close"].values, index=[d.date() for d in h.index])
            src = "Yahoo AUDUSD=X"
        for d, v in new.items():
            if d not in self.source or self.source[d] != "RBA F11.1":  # never overwrite RBA with Yahoo
                self.rates.loc[d] = v
                self.source[d] = src
        self.rates = self.rates.sort_index()
        self._save()

    def _save(self) -> None:
        ensure_dirs()
        pd.DataFrame({
            "date": list(self.rates.index),
            "usd_per_aud": self.rates.values,
            "source": [self.source[d] for d in self.rates.index],
        }).to_csv(self.cache_path, index=False)

    def lookup(self, d: date) -> tuple[float, date, str]:
        """(AUD per 1 USD, rate date used, source) for a transaction on date d."""
        for attempt in range(2):
            if len(self.rates):
                prior = self.rates[self.rates.index <= d]
                if len(prior) and (d - prior.index[-1]) <= timedelta(days=MAX_GAP_DAYS):
                    rd = prior.index[-1]
                    return 1.0 / float(prior.iloc[-1]), rd, self.source.get(rd, "?")
            if attempt == 0 and not self._refreshed:
                self.refresh()
        raise LookupError(f"No AUD/USD rate available on or before {d}")
