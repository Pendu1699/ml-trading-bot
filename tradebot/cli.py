"""Command line: python -m tradebot <command>"""
from __future__ import annotations

import argparse
from datetime import date

import pandas as pd

from .config import KILL_SWITCH, REPORT_DIR, Settings


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="tradebot", description="ETF trading bot with ML + ATO-ready records")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("backtest", help="walk-forward backtest of every strategy vs buy & hold")
    b.add_argument("--refresh", action="store_true", help="re-download prices")

    sub.add_parser("train", help="train the ML model on all history")

    r = sub.add_parser("run", help="sync records, check limits, trade toward targets (run daily)")
    r.add_argument("--force", action="store_true", help="recompute targets now instead of waiting for the monthly rebalance")
    r.add_argument("--dry-run", action="store_true", help="show planned orders without sending")

    sub.add_parser("status", help="account, positions, targets")
    sub.add_parser("sync", help="pull fills/dividends/fees from the broker into the ledger + Excel")

    rp = sub.add_parser("report", help="build the Excel tax workbook")
    rp.add_argument("--mode", default=None, help="live or paper (default: current TRADING_MODE)")
    rp.add_argument("--fy", default=None, help="financial year e.g. 2026-27 (default: all years)")

    c = sub.add_parser("add-cash", help="record a deposit/withdrawal in AUD (e.g. bank -> broker)")
    c.add_argument("kind", choices=["deposit", "withdrawal"])
    c.add_argument("aud", type=float)
    c.add_argument("--usd", type=float, default=None, help="USD amount received/sent, if known")
    c.add_argument("--date", default=str(date.today()))
    c.add_argument("--note", default="")

    e = sub.add_parser("add-expense", help="record an expense (keep the receipt!)")
    e.add_argument("description")
    e.add_argument("aud", type=float)
    e.add_argument("--category", default="other")
    e.add_argument("--receipt", default="", help="where the receipt is stored")
    e.add_argument("--date", default=str(date.today()))

    sub.add_parser("stop", help="create the kill switch: all trading halts")
    sub.add_parser("resume", help="remove the kill switch")
    sub.add_parser("secure-account", help="switch off margin borrowing and shorting on the broker account")
    sub.add_parser("reset-halt", help="clear a max-drawdown halt after reviewing what happened")

    a = ap.parse_args(argv)
    s = Settings()

    if a.cmd == "backtest":
        from .backtest import run_backtest
        summary, _, ml = run_backtest(s, refresh=a.refresh)
        pd.set_option("display.width", 200)
        print(f"\nOut-of-sample period: {ml['oos_start']} -> {ml['oos_end']}  "
              f"(ML retrained {ml['folds']} times)")
        print(f"ML out-of-sample AUC {ml['oos_auc']:.3f}, accuracy {ml['oos_accuracy']:.1%} "
              f"(0.500 / 50% = coin flip)\n")
        print(summary.round(2).to_string())
        print(f"\nSaved: {REPORT_DIR / 'backtest_summary.csv'}, {REPORT_DIR / 'backtest.png'}")
    elif a.cmd == "train":
        from .data import load_prices
        from .features import build_panel
        from .model import train_final
        from .strategies import add_strategy_scores
        panel = add_strategy_scores(build_panel(load_prices(s.all_tickers, s.history_start), s.benchmark,
                                                s.horizon_days))
        bundle = train_final(panel, s)
        print(f"Model trained on data to {bundle['data_end']}, saved.")
    elif a.cmd == "run":
        from .live import run
        run(s, force=a.force, dry_run=a.dry_run)
    elif a.cmd == "status":
        from .live import status
        status(s)
    elif a.cmd == "sync":
        from .broker import AlpacaBroker
        from .fx import FxRates
        from .ledger import Ledger
        from .live import sync_and_report
        sync_and_report(AlpacaBroker(s), Ledger(), FxRates(), s.mode)
    elif a.cmd == "report":
        from .excel_report import build_report
        from .ledger import Ledger
        print(f"Saved: {build_report(Ledger(), a.mode or s.mode, a.fy)}")
    elif a.cmd == "add-cash":
        from .fx import FxRates
        from .ledger import Ledger
        led = Ledger()
        d = date.fromisoformat(a.date)
        led.add_cash(mode=s.mode, day=d, kind=a.kind, amount_aud=a.aud, amount_usd=a.usd,
                     fx=FxRates(), note=a.note)
        led.commit()
        print(f"Recorded {a.kind} of A${a.aud:.2f} on {d} ({s.mode}).")
    elif a.cmd == "add-expense":
        from .ledger import Ledger
        led = Ledger()
        led.add_expense(date.fromisoformat(a.date), a.description, a.category, a.aud, a.receipt)
        led.commit()
        print(f"Recorded expense A${a.aud:.2f}: {a.description}")
    elif a.cmd == "stop":
        KILL_SWITCH.write_text("Trading halted by user\n")
        print("Kill switch ON. The bot will not trade until you run `python -m tradebot resume`.")
    elif a.cmd == "resume":
        KILL_SWITCH.unlink(missing_ok=True)
        print("Kill switch removed.")
    elif a.cmd == "secure-account":
        from .broker import AlpacaBroker
        cfg = AlpacaBroker(s).make_cash_only()
        print(f"{s.mode} account: no_shorting={cfg.get('no_shorting')}, "
              f"max_margin_multiplier={cfg.get('max_margin_multiplier')}")
    elif a.cmd == "reset-halt":
        from .risk import State
        st = State()
        st.mode(s.mode).pop("halted", None)
        st.mode(s.mode).pop("peak_equity", None)
        st.save()
        print(f"Halt cleared for {s.mode} mode.")


if __name__ == "__main__":
    main()
