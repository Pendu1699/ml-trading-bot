"""Excel workbook of everything the ATO / your tax agent needs."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .config import REPORT_DIR, ensure_dirs
from .ledger import Ledger
from .tax import cgt_events, fy_label, fy_summary, open_parcels

NOTES = [
    ("What this is", "Automatically generated record of all trading activity, in AUD, for Australian tax purposes."),
    ("Not tax advice", "Figures are calculated by software. Have a registered tax agent review them before lodging."),
    ("Tax status assumed", "Investor (capital account): gains/losses are capital gains/losses (CGT). "
                           "If you might be a share trader (revenue account), ask your tax agent."),
    ("Currency", "Each transaction converted to AUD at the RBA F11.1 AUD/USD rate for the trade date "
                 "(Australia/Sydney), or the most recent prior business day. Rate and source are shown per row."),
    ("Parcel matching", "First-in-first-out (FIFO): the earliest shares bought are treated as sold first."),
    ("Cost base", "Purchase price plus brokerage/fees, in AUD at the purchase date's rate."),
    ("CGT discount", "50% discount applied only to gains on shares held at least 12 months. "
                     "Losses offset non-discount gains first, then discount gains."),
    ("Tax return mapping", "Net capital gain -> Item 18 (Capital gains). Foreign dividends -> Item 20 "
                           "(Foreign source income). Foreign tax withheld -> Item 20 foreign income tax offset."),
    ("Wash sales", "The ATO may disallow losses from selling and quickly re-buying mainly for a tax benefit. "
                   "The Decisions sheet records the algorithm's reason for each rebalance."),
    ("Record keeping", "Keep these records for at least 5 years after lodging the return that reports each sale."),
    ("Expenses", "Expenses (data, server, software) are listed separately. Ask your tax agent which are deductible."),
]


def build_report(ledger: Ledger, mode: str = "live", fy: str | None = None, out: Path | None = None) -> Path:
    ensure_dirs()
    trades = ledger.df("trades", mode)
    income = ledger.df("income", mode)
    cash = ledger.df("cash_movements", mode)
    expenses = ledger.df("expenses")
    decisions = ledger.df("decisions", mode)

    events = cgt_events(trades)
    summary = fy_summary(events, income)
    holdings = open_parcels(trades)

    if not trades.empty:
        trades = trades.assign(
            fy=trades["trade_date_au"].map(lambda s: fy_label(date.fromisoformat(s))),
            value_usd=trades["qty"] * trades["price_usd"],
        )
        trades["value_aud"] = trades["value_usd"] * trades["aud_per_usd"]
        trades["fees_aud"] = trades["fees_usd"] * trades["aud_per_usd"]
        trades = trades[["fy", "trade_date_au", "executed_at_utc", "symbol", "side", "qty", "price_usd",
                         "value_usd", "fees_usd", "aud_per_usd", "fx_date", "fx_source", "value_aud",
                         "fees_aud", "order_id", "id", "broker", "mode"]]
    if not income.empty:
        income = income.assign(fy=income["date"].map(lambda s: fy_label(date.fromisoformat(s))),
                               amount_aud=income["amount_usd"] * income["aud_per_usd"])
        income = income[["fy", "date", "symbol", "kind", "amount_usd", "aud_per_usd", "fx_date", "fx_source",
                         "amount_aud", "description", "id", "broker", "mode"]]
    if not cash.empty:
        cash = cash.drop(columns=["raw_json"])
    if not expenses.empty:
        expenses = expenses.assign(fy=expenses["date"].map(lambda s: fy_label(date.fromisoformat(s))))

    if fy:
        def keep(df):
            return df[df["fy"] == fy] if not df.empty and "fy" in df else df
        trades, income, events, expenses = keep(trades), keep(income), keep(events), keep(expenses)
        if not cash.empty:
            cash = cash[cash["date"].map(lambda s: fy_label(date.fromisoformat(s))) == fy]

    out = out or REPORT_DIR / f"tax_records_{mode}{'_FY' + fy if fy else ''}.xlsx"
    sheets = {
        "Summary": summary,
        "CGT Events": events,
        "Trades": trades,
        "Dividends & Withholding": income,
        "Cash In-Out": cash,
        "Holdings (cost base)": holdings,
        "Expenses": expenses,
        "Decisions": decisions,
        "Notes": pd.DataFrame(NOTES, columns=["Topic", "Detail"]),
    }
    with pd.ExcelWriter(out, engine="openpyxl") as xw:
        for name, df in sheets.items():
            (df if not df.empty else pd.DataFrame({"(no records yet)": []})).to_excel(xw, sheet_name=name, index=False)
            _format(xw.sheets[name])
    return out


def _format(ws) -> None:
    head_fill = PatternFill("solid", fgColor="1F3864")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    for i, col in enumerate(ws.columns, start=1):
        header = str(col[0].value or "")
        width = min(max([len(header)] + [len(str(c.value)) for c in col[1:200] if c.value is not None]) + 2, 60)
        ws.column_dimensions[get_column_letter(i)].width = width
        is_money = "aud" in header.lower() or "usd" in header.lower()
        for c in col[1:]:
            if isinstance(c.value, float):
                c.number_format = "#,##0.00" if is_money and "per_usd" not in header else "0.000000"
            if ws.title == "Notes":
                c.alignment = Alignment(wrap_text=True, vertical="top")


def export_paper_log(ledger: Ledger, out_dir: Path) -> None:
    """Plain CSV log of PAPER activity, kept in git so it's visible on GitHub.

    Live (real money) records are never written here: they stay in data/ and reports/.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    trades = ledger.df("trades", "paper").drop(columns=["raw_json"])
    trades.sort_values("executed_at_utc").to_csv(out_dir / "trades.csv", index=False)
    income = ledger.df("income", "paper").drop(columns=["raw_json"])
    income.sort_values("date").to_csv(out_dir / "dividends_fees.csv", index=False)
    ledger.df("decisions", "paper").to_csv(out_dir / "decisions.csv", index=False)
