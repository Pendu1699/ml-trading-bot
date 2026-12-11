"""Technical features, cross-sectional ranks, market regime, and ML labels.

Every feature at date t uses only data up to and including the close of t.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# Columns that are NOT model inputs (raw price / future-looking labels)
NON_FEATURES = {"close", "fwd_ret", "fwd_excess", "label"}


def rsi(close: pd.Series, n: int) -> pd.Series:
    delta = close.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / down.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100.0).where(close.notna())


def ticker_features(df: pd.DataFrame) -> pd.DataFrame:
    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"]
    f = pd.DataFrame(index=df.index.rename("date"))
    f["close"] = c

    for n in (1, 5, 10, 21, 63, 126):
        f[f"ret_{n}"] = c.pct_change(n)
    f["mom_12_1"] = c.shift(21) / c.shift(252) - 1  # classic 12-month momentum skipping last month

    logret = np.log(c).diff()
    f["vol_21"] = logret.rolling(21).std() * np.sqrt(252)
    f["vol_63"] = logret.rolling(63).std() * np.sqrt(252)
    f["vol_ratio"] = f["vol_21"] / f["vol_63"]

    sma20, sma50, sma200 = c.rolling(20).mean(), c.rolling(50).mean(), c.rolling(200).mean()
    f["px_sma20"] = c / sma20 - 1
    f["px_sma50"] = c / sma50 - 1
    f["px_sma200"] = c / sma200 - 1
    f["sma50_sma200"] = sma50 / sma200 - 1

    f["rsi_2"] = rsi(c, 2)
    f["rsi_14"] = rsi(c, 14)
    f["bb_z"] = (c - sma20) / c.rolling(20).std()

    ema12, ema26 = c.ewm(span=12, adjust=False).mean(), c.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    f["macd_hist"] = (macd - macd.ewm(span=9, adjust=False).mean()) / c

    hi55, lo55 = c.rolling(55).max(), c.rolling(55).min()
    f["chan_pos_55"] = (c - lo55) / (hi55 - lo55)
    f["dist_high_252"] = c / c.rolling(252).max() - 1

    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    f["atr_14"] = tr.rolling(14).mean() / c
    f["vol_z"] = (v - v.rolling(21).mean()) / v.rolling(21).std()
    return f.replace([np.inf, -np.inf], np.nan)


def build_panel(prices: dict[str, pd.DataFrame], benchmark: str, horizon: int) -> pd.DataFrame:
    """Long panel indexed by (date, ticker) with features and labels."""
    frames = []
    for t, df in prices.items():
        f = ticker_features(df)
        f["ticker"] = t
        frames.append(f)
    panel = pd.concat(frames).reset_index().set_index(["date", "ticker"]).sort_index()

    # Market regime features from the benchmark
    mkt = ticker_features(prices[benchmark])[["ret_21", "ret_63", "vol_21", "px_sma200"]].add_prefix("mkt_")
    panel = panel.join(mkt, on="date")

    # Cross-sectional ranks (how each ETF compares to the others that day)
    by_date = panel.groupby(level="date")
    for col in ("ret_21", "ret_63", "mom_12_1", "vol_21", "px_sma200", "rsi_14"):
        panel[f"{col}_xrank"] = by_date[col].rank(pct=True)

    # Labels: did this ETF beat the universe average over the next `horizon` days?
    fwd = panel.groupby(level="ticker")["close"].transform(lambda s: s.shift(-horizon) / s - 1)
    panel["fwd_ret"] = fwd
    panel["fwd_excess"] = fwd - fwd.groupby(level="date").transform("mean")
    panel["label"] = np.where(panel["fwd_excess"].isna(), np.nan, (panel["fwd_excess"] > 0).astype(float))
    return panel


def feature_columns(panel: pd.DataFrame) -> list[str]:
    return [c for c in panel.columns if c not in NON_FEATURES]
