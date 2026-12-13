"""Settings and paths. Secrets come from .env (never committed)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
PRICE_DIR = DATA_DIR / "prices"
MODEL_DIR = ROOT / "models"
REPORT_DIR = ROOT / "reports"
STATE_FILE = DATA_DIR / "state.json"
LEDGER_DB = DATA_DIR / "ledger.db"
FX_CACHE = DATA_DIR / "fx_audusd.csv"
KILL_SWITCH = ROOT / "STOP"  # create a file called STOP in the project folder to halt all trading

LIVE_CONFIRM_PHRASE = "I-ACCEPT-REAL-MONEY-RISK"

# HARD LIMIT written into the code: no .env setting can raise the bot above this.
# To change it you must edit this line on purpose.
HARD_MAX_CAPITAL_USD = 1000.0

# Broad, liquid ETFs: asset classes and sectors. Using ETFs (not hand-picked
# winning stocks) keeps the backtest honest: no survivorship bias.
DEFAULT_UNIVERSE = [
    "SPY", "QQQ", "IWM", "EFA", "EEM",          # equities: US large/tech/small, intl, EM
    "TLT", "IEF", "GLD",                          # bonds, gold
    "XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLU",  # US sectors
]

STRATEGY_NAMES = ["trend", "momentum", "mean_reversion", "breakout", "macd", "bollinger", "ensemble"]


def _env(name: str, default: str) -> str:
    v = os.getenv(name)
    return v if v not in (None, "") else default


@dataclass
class Settings:
    universe: list[str] = field(default_factory=lambda: list(DEFAULT_UNIVERSE))
    benchmark: str = "SPY"
    history_start: str = "2006-01-01"

    # Signal / portfolio
    horizon_days: int = 21         # model predicts the next ~month (21 trading days)
    rebalance_days: int = 21       # pick new targets monthly (weekly cost too much in fees)
    top_n: int = 3                 # hold at most 3 ETFs
    prob_threshold: float = 0.52   # ML: only buy if P(outperform) above this
    max_position_pct: float = 0.34 # no single holding above 34% of capital
    regime_filter: bool = True     # halve exposure when SPY is below its 200-day average

    # Backtest realism
    cost_bps: float = 10.0         # spread + slippage per $ traded (0.10%)
    execution_lag: int = 1         # trade the day AFTER the signal (no peeking)

    # ML walk-forward
    min_train_days: int = 756      # 3 years of history before the first prediction
    retrain_every: int = 63        # retrain each quarter

    # Live / paper trading
    mode: str = field(default_factory=lambda: _env("TRADING_MODE", "paper").lower())
    live_strategy: str = field(default_factory=lambda: _env("LIVE_STRATEGY", "ml"))
    max_capital_usd: float = field(
        default_factory=lambda: min(float(_env("MAX_CAPITAL_USD", "100")), HARD_MAX_CAPITAL_USD))
    max_daily_loss_pct: float = 0.05   # stop trading for the day after a 5% daily loss
    max_drawdown_pct: float = 0.20     # halt completely after a 20% fall from peak (manual reset)
    min_trade_usd: float = 2.0         # ignore trades smaller than this
    drift_band_pct: float = 0.05       # only trade a holding if it is >5% of capital off target
    model_max_age_days: int = 30       # retrain the live model monthly

    @property
    def all_tickers(self) -> list[str]:
        return sorted(set(self.universe) | {self.benchmark})


def ensure_dirs() -> None:
    for d in (DATA_DIR, PRICE_DIR, MODEL_DIR, REPORT_DIR):
        d.mkdir(parents=True, exist_ok=True)
