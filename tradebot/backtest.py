"""Honest walk-forward backtest of every strategy vs simply buying SPY.

Realism built in:
- signals at close of day t are traded on day t+1 (execution_lag), then held
- 0.10% cost charged on every dollar traded (spread + slippage)
- ML is only scored on data it was never trained on
- everything is compared over the SAME out-of-sample period
Simplification: weights are held constant between weekly rebalances (no drift).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import REPORT_DIR, STRATEGY_NAMES, Settings, ensure_dirs
from .data import close_panel, load_prices
from .features import build_panel
from .model import walk_forward
from .portfolio import regime_series, scores_to_weights
from .strategies import add_strategy_scores


def simulate(weights: pd.DataFrame, returns: pd.DataFrame, cost_bps: float, lag: int) -> pd.DataFrame:
    w = weights.reindex(index=returns.index, columns=returns.columns).ffill().fillna(0.0)
    held = w.shift(1 + lag).fillna(0.0)
    gross = (held * returns.fillna(0.0)).sum(axis=1)
    turnover = w.diff().abs().sum(axis=1)
    turnover.iloc[0] = w.iloc[0].abs().sum()
    cost = turnover.shift(lag).fillna(0.0) * cost_bps / 1e4
    net = gross - cost
    return pd.DataFrame({
        "gross": gross, "cost": cost, "net": net,
        "equity": (1 + net).cumprod(), "turnover": turnover, "exposure": held.sum(axis=1),
    })


def metrics(sim: pd.DataFrame) -> dict:
    net = sim["net"]
    years = len(net) / 252
    eq = sim["equity"]
    vol = net.std() * np.sqrt(252)
    return {
        "total_return_%": (eq.iloc[-1] - 1) * 100,
        "CAGR_%": (eq.iloc[-1] ** (1 / years) - 1) * 100,
        "volatility_%": vol * 100,
        "sharpe": (net.mean() * 252) / vol if vol > 0 else 0.0,
        "max_drawdown_%": (eq / eq.cummax() - 1).min() * 100,
        "turnover_per_yr": sim["turnover"].sum() / years,
        "avg_invested_%": sim["exposure"].mean() * 100,
        "costs_paid_%": sim["cost"].sum() * 100,
    }


def run_backtest(s: Settings, refresh: bool = False, save: bool = True) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    print("Loading prices...")
    prices = load_prices(s.all_tickers, s.history_start, refresh=refresh)
    print("Building features...")
    panel = add_strategy_scores(build_panel(prices, s.benchmark, s.horizon_days))
    print("Walk-forward ML training (this takes a minute)...")
    probs, ml_stats = walk_forward(panel, s)

    oos_start = probs.index.get_level_values("date").min()
    closes = close_panel(prices)
    returns = closes.pct_change().loc[oos_start:]
    eval_dates = returns.index
    rebal = eval_dates[:: s.rebalance_days]
    regime = regime_series(panel)

    sims = {}
    sims["ml"] = simulate(scores_to_weights(probs, s, rebal, regime, s.prob_threshold),
                          returns, s.cost_bps, s.execution_lag)
    for name in STRATEGY_NAMES:
        w = scores_to_weights(panel[f"strat_{name}"], s, rebal, regime, 0.0)
        sims[name] = simulate(w, returns, s.cost_bps, s.execution_lag)

    # Baselines
    bh = pd.DataFrame(0.0, index=[eval_dates[0]], columns=returns.columns)
    bh[s.benchmark] = 1.0
    sims["BASELINE buy&hold SPY"] = simulate(bh, returns, 0.0, 0)
    ew_dates = eval_dates[::21]
    avail = closes.loc[ew_dates].notna()
    ew = avail.div(avail.sum(axis=1), axis=0)
    sims["BASELINE equal-weight all ETFs"] = simulate(ew, returns, s.cost_bps, s.execution_lag)

    summary = pd.DataFrame({k: metrics(v) for k, v in sims.items()}).T.sort_values("sharpe", ascending=False)
    equity = pd.DataFrame({k: v["equity"] for k, v in sims.items()})
    ml_stats["oos_start"] = str(oos_start.date())
    ml_stats["oos_end"] = str(eval_dates[-1].date())

    if save:
        ensure_dirs()
        summary.round(3).to_csv(REPORT_DIR / "backtest_summary.csv")
        equity.to_csv(REPORT_DIR / "backtest_equity.csv")
        _plot(equity, s)
    return summary, equity, ml_stats


def _plot(equity: pd.DataFrame, s: Settings) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    fig, ax = plt.subplots(figsize=(11, 6))
    for col in equity.columns:
        lw = 2.5 if col.startswith("BASELINE") or col == "ml" else 1.0
        ax.plot(equity.index, equity[col] * 100, label=col, linewidth=lw)
    ax.set_yscale("log")
    ax.set_title("Growth of $100 (out-of-sample, after costs)")
    ax.set_ylabel("$ (log scale)")
    ax.legend(fontsize=8, ncol=2)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(REPORT_DIR / "backtest.png", dpi=120)
    plt.close(fig)
