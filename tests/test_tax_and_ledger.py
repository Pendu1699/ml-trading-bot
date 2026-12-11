from datetime import date, datetime, timezone

import pandas as pd
import pytest
from openpyxl import load_workbook

from tradebot.excel_report import build_report
from tradebot.fx import FxRates, parse_rba_csv
from tradebot.ledger import Ledger
from tradebot.tax import cgt_events, discount_eligible, fy_label, fy_summary


class FixedFx(FxRates):
    """AUD per USD = 1.5 every day (USD per AUD 0.6667), no network."""
    def __init__(self):
        self.rates = pd.Series(dtype=float)
        self.source = {}
        self._refreshed = True

    def lookup(self, d):
        return 1.5, d, "test"


def trade(id, day, side, qty, price, fees=0.0, sym="SPY", rate=1.5):
    return {"id": id, "executed_at_utc": f"{day}T15:00:00+00:00", "trade_date_au": day, "symbol": sym,
            "side": side, "qty": qty, "price_usd": price, "fees_usd": fees, "aud_per_usd": rate}


def test_fy_label():
    assert fy_label(date(2026, 6, 30)) == "2025-26"
    assert fy_label(date(2026, 7, 1)) == "2026-27"


def test_discount_needs_more_than_12_months():
    assert not discount_eligible(date(2025, 1, 10), date(2026, 1, 10))
    assert discount_eligible(date(2025, 1, 10), date(2026, 1, 11))
    assert discount_eligible(date(2024, 2, 29), date(2025, 3, 2))


def test_fifo_partial_matching_and_fees():
    t = pd.DataFrame([
        trade("b1", "2025-08-01", "buy", 1.0, 100.0, fees=1.0),
        trade("b2", "2025-09-01", "buy", 1.0, 110.0),
        trade("s1", "2025-10-01", "sell", 1.5, 120.0, fees=1.5),
    ])
    ev = cgt_events(t)
    assert list(ev["buy_id"]) == ["b1", "b2"]
    assert ev["qty"].tolist() == [1.0, 0.5]
    # parcel 1: cost (100+1)*1.5=151.5 ; proceeds (1.5*120-1.5)/1.5*1*1.5 = 178.5
    assert ev.iloc[0]["cost_base_aud"] == pytest.approx(151.5)
    assert ev.iloc[0]["proceeds_aud"] == pytest.approx(178.5)
    assert ev.iloc[1]["gain_aud"] == pytest.approx(0.5 * 119 * 1.5 - 0.5 * 110 * 1.5)
    assert (ev["fy"] == "2025-26").all()


def test_losses_offset_non_discount_first_then_discount_and_carry_forward():
    ev = pd.DataFrame({
        "fy": ["2025-26", "2025-26", "2025-26", "2026-27"],
        "gain_aud": [100.0, 200.0, -150.0, -50.0],
        "discount_eligible": [False, True, False, False],
    })
    s = fy_summary(ev, pd.DataFrame()).set_index("Financial year")
    # 150 loss wipes 100 non-discount, 50 off the 200 discount gain -> 150 * 50% = 75
    assert s.loc["2025-26", "NET CAPITAL GAIN (Item 18) AUD"] == pytest.approx(75)
    assert s.loc["2026-27", "Net capital losses carried forward AUD"] == pytest.approx(50)


def test_parse_rba_csv():
    text = ("﻿F11.1  EXCHANGE RATES\nTitle,A$1=USD,TWI\nSeries ID,FXRUSD,FXRTWI\n"
            "03-Jan-2023,0.6828,61.40\n04-Jan-2023,,61.5\n")
    s = parse_rba_csv(text)
    assert s.to_dict() == {date(2023, 1, 3): 0.6828}


def test_ledger_sync_and_excel(tmp_path):
    led = Ledger(tmp_path / "l.db")
    fx = FixedFx()
    acts = [
        {"id": "a1", "activity_type": "FILL", "transaction_time": "2026-08-03T14:00:00Z", "side": "buy",
         "symbol": "SPY", "qty": "0.1", "price": "500", "order_id": "o1"},
        {"id": "a2", "activity_type": "FILL", "transaction_time": "2026-08-10T14:00:00Z", "side": "sell",
         "symbol": "SPY", "qty": "0.1", "price": "520", "order_id": "o2"},
        {"id": "a3", "activity_type": "DIV", "date": "2026-08-05", "symbol": "SPY", "net_amount": "0.20"},
        {"id": "a4", "activity_type": "DIVNRA", "date": "2026-08-05", "symbol": "SPY", "net_amount": "-0.03"},
        {"id": "a5", "activity_type": "CSD", "date": "2026-08-01", "net_amount": "65"},
    ]
    assert led.sync_alpaca(acts, "paper", fx) == 5
    assert led.sync_alpaca(acts, "paper", fx) == 0  # idempotent
    led.add_expense(date(2026, 8, 1), "data subscription", "data", 10.0, "email 1 Aug")
    led.commit()

    out = build_report(led, "paper", out=tmp_path / "r.xlsx")
    wb = load_workbook(out)
    assert {"Summary", "CGT Events", "Trades", "Dividends & Withholding", "Notes"} <= set(wb.sheetnames)
    summ = pd.read_excel(out, sheet_name="Summary").set_index("Financial year")
    assert summ.loc["2026-27", "NET CAPITAL GAIN (Item 18) AUD"] == pytest.approx(0.1 * 20 * 1.5)
    assert summ.loc["2026-27", "Foreign tax withheld AUD (foreign income tax offset)"] == pytest.approx(0.045)
    # trade date is the Australian date (14:00 UTC = next morning in Sydney)
    trades = pd.read_excel(out, sheet_name="Trades")
    assert trades["trade_date_au"].tolist() == ["2026-08-04", "2026-08-11"]


def test_live_mode_requires_confirmation(monkeypatch):
    from tradebot.broker import guard_mode
    from tradebot.config import Settings
    monkeypatch.delenv("LIVE_TRADING_CONFIRM", raising=False)
    with pytest.raises(SystemExit):
        guard_mode(Settings(mode="live"))
    guard_mode(Settings(mode="paper"))


_ = datetime, timezone
