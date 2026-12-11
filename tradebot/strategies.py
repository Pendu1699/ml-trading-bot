"""Classic rule-based strategies. Each returns a score in [-1, 1] per (date, ticker).

Positive = want to own it. The bot is long-only (no shorting), so negative
scores just mean "don't hold". The ML model also gets these scores as inputs.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def trend(p: pd.DataFrame) -> pd.Series:
    """Trend following: price above 50-day average and 50-day above 200-day."""
    up = (p["px_sma50"] > 0) & (p["sma50_sma200"] > 0)
    down = (p["px_sma50"] < 0) & (p["sma50_sma200"] < 0)
    return pd.Series(np.where(up, 1.0, np.where(down, -1.0, 0.0)), index=p.index)


def momentum(p: pd.DataFrame) -> pd.Series:
    """Cross-sectional 12-1 month momentum; never positive if absolute momentum is negative."""
    s = 2 * p["mom_12_1_xrank"] - 1
    s = s.where(p["mom_12_1"] >= 0, np.minimum(s, 0))
    return s.fillna(0.0)


def mean_reversion(p: pd.DataFrame) -> pd.Series:
    """Short-term pullback in an uptrend: RSI(2) < 10 while above the 200-day average."""
    buy = (p["rsi_2"] < 10) & (p["px_sma200"] > 0)
    sell = p["rsi_2"] > 90
    return pd.Series(np.where(buy, 1.0, np.where(sell, -1.0, 0.0)), index=p.index)


def breakout(p: pd.DataFrame) -> pd.Series:
    """Donchian channel position: near the 55-day high = strong."""
    return (2 * p["chan_pos_55"] - 1).clip(-1, 1).fillna(0.0)


def macd(p: pd.DataFrame) -> pd.Series:
    return np.sign(p["macd_hist"]).fillna(0.0)


def bollinger(p: pd.DataFrame) -> pd.Series:
    """Bollinger band reversion: below the lower band = buy."""
    return (-p["bb_z"] / 2).clip(-1, 1).fillna(0.0)


STRATEGIES = {
    "trend": trend,
    "momentum": momentum,
    "mean_reversion": mean_reversion,
    "breakout": breakout,
    "macd": macd,
    "bollinger": bollinger,
}


def add_strategy_scores(panel: pd.DataFrame) -> pd.DataFrame:
    for name, fn in STRATEGIES.items():
        panel[f"strat_{name}"] = fn(panel)
    panel["strat_ensemble"] = panel[[f"strat_{n}" for n in STRATEGIES]].mean(axis=1)
    return panel
