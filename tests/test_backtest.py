import numpy as np
import pandas as pd
import pytest

from tradebot.backtest import simulate
from tradebot.config import Settings
from tradebot.features import build_panel
from tradebot.portfolio import pick_weights
from tradebot.strategies import add_strategy_scores


def test_simulate_lag_and_costs():
    idx = pd.date_range("2024-01-01", periods=4, freq="B")
    rets = pd.DataFrame({"A": [0.0, 0.10, 0.10, 0.10]}, index=idx)
    w = pd.DataFrame({"A": [1.0]}, index=[idx[0]])
    sim = simulate(w, rets, cost_bps=10, lag=1)
    # decided day0, traded day1 (cost), held from day2
    assert sim["gross"].tolist() == pytest.approx([0, 0, 0.10, 0.10])
    assert sim["cost"].tolist() == pytest.approx([0, 0.001, 0, 0])


def test_pick_weights_caps_and_regime():
    s = Settings(top_n=3, max_position_pct=0.34)
    sc = pd.Series({"A": 0.9, "B": 0.8, "C": -0.1, "D": 0.7, "E": 0.1})
    w = pick_weights(sc, s, risk_on=True, min_score=0.0)
    assert w[["A", "B", "D"]].tolist() == pytest.approx([1 / 3] * 3) and w["E"] == 0
    w1 = pick_weights(pd.Series({"A": 0.9}), s, risk_on=False, min_score=0.0)
    assert w1["A"] == pytest.approx(0.17)


def test_features_have_no_lookahead():
    rng = np.random.default_rng(0)
    idx = pd.date_range("2015-01-01", periods=400, freq="B")
    prices = {}
    for t in ("SPY", "AAA"):
        c = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(idx)))), index=idx)
        prices[t] = pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1e6})
    full = add_strategy_scores(build_panel(prices, "SPY", 5))
    cut = {t: df.iloc[:300] for t, df in prices.items()}
    part = add_strategy_scores(build_panel(cut, "SPY", 5))
    day = idx[299]
    cols = [c for c in part.columns if c not in ("fwd_ret", "fwd_excess", "label")]
    pd.testing.assert_frame_equal(full.loc[day, cols], part.loc[day, cols])
