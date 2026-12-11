"""Turn strategy scores into target portfolio weights (long-only, capped)."""
from __future__ import annotations

import pandas as pd

from .config import Settings


def pick_weights(scores: pd.Series, s: Settings, risk_on: bool, min_score: float) -> pd.Series:
    """scores: ticker -> score for ONE date. Returns ticker -> weight (sums to <= 1)."""
    w = pd.Series(0.0, index=scores.index)
    chosen = scores.dropna()
    chosen = chosen[chosen > min_score].nlargest(s.top_n)
    if len(chosen):
        w[chosen.index] = min(1.0 / len(chosen), s.max_position_pct)
    if s.regime_filter and not risk_on:
        w *= 0.5  # market below its 200-day average: keep half in cash
    return w


def scores_to_weights(score: pd.Series, s: Settings, rebalance_dates, regime: pd.Series,
                      min_score: float = 0.0) -> pd.DataFrame:
    """score indexed (date, ticker) -> DataFrame of target weights, set only on rebalance dates."""
    wide = score.unstack("ticker")
    rows = {}
    for d in rebalance_dates:
        if d in wide.index:
            rows[d] = pick_weights(wide.loc[d], s, bool(regime.get(d, True)), min_score)
    return pd.DataFrame(rows).T.reindex(columns=wide.columns)


def regime_series(panel: pd.DataFrame) -> pd.Series:
    """True when the benchmark is above its 200-day average (unknown early data counts as True)."""
    m = panel["mkt_px_sma200"].groupby(level="date").first()
    return (m > 0) | m.isna()
