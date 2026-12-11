"""Daily price data from Yahoo Finance, cached on disk."""
from __future__ import annotations

import time
from datetime import date

import pandas as pd
import yfinance as yf

from .config import PRICE_DIR, ensure_dirs

COLS = ["Open", "High", "Low", "Close", "Volume"]


def _download(ticker: str, start: str) -> pd.DataFrame:
    for attempt in range(3):
        try:
            df = yf.Ticker(ticker).history(start=start, auto_adjust=True)
            if not df.empty:
                df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
                df.index.name = "date"
                return df[COLS].dropna(subset=["Close"])
        except Exception as e:  # network hiccups
            print(f"  download {ticker} failed ({e}); retrying")
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Could not download prices for {ticker}")


def load_prices(tickers: list[str], start: str, refresh: bool = False) -> dict[str, pd.DataFrame]:
    """Return {ticker: OHLCV DataFrame}. Uses today's cache unless refresh=True."""
    ensure_dirs()
    out = {}
    for t in tickers:
        path = PRICE_DIR / f"{t}.csv"
        fresh = path.exists() and date.fromtimestamp(path.stat().st_mtime) == date.today()
        if fresh and not refresh:
            df = pd.read_csv(path, index_col="date", parse_dates=["date"])
        else:
            df = _download(t, start)
            df.to_csv(path)
        out[t] = df
    return out


def close_panel(prices: dict[str, pd.DataFrame]) -> pd.DataFrame:
    return pd.DataFrame({t: df["Close"] for t, df in prices.items()}).sort_index()
