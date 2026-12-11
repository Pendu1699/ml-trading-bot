"""Australian capital gains calculations (general method; check with a registered tax agent).

- Cost base = purchase price + brokerage/fees, converted to AUD at the trade date's rate
- Proceeds  = sale price - fees, in AUD at the sale date's rate
- Parcels matched first-in-first-out (FIFO): the ATO accepts FIFO for identical shares
- 50% CGT discount only if held at least 12 months (sale after the 1-year anniversary)
- Financial year runs 1 July - 30 June
- Capital losses offset non-discount gains first, then discount gains; discount applied after.
  Unused net capital losses carry forward to later years.
"""
from __future__ import annotations

from collections import deque
from datetime import date

import pandas as pd

EPS = 1e-9


def fy_label(d: date) -> str:
    start = d.year if d.month >= 7 else d.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def _anniversary(d: date) -> date:
    try:
        return d.replace(year=d.year + 1)
    except ValueError:  # 29 Feb
        return date(d.year + 1, 3, 1)


def discount_eligible(acquired: date, disposed: date) -> bool:
    return disposed > _anniversary(acquired)


def cgt_events(trades: pd.DataFrame) -> pd.DataFrame:
    """One row per (sale, matched purchase parcel)."""
    cols = ["fy", "symbol", "acquired", "disposed", "qty", "days_held", "cost_base_aud",
            "proceeds_aud", "gain_aud", "discount_eligible", "buy_id", "sell_id", "warning"]
    if trades.empty:
        return pd.DataFrame(columns=cols)
    t = trades.sort_values(["executed_at_utc", "id"])
    parcels: dict[str, deque] = {}
    rows = []
    for r in t.itertuples():
        d = date.fromisoformat(r.trade_date_au)
        value_aud = r.qty * r.price_usd * r.aud_per_usd
        fees_aud = (r.fees_usd or 0.0) * r.aud_per_usd
        q = parcels.setdefault(r.symbol, deque())
        if r.side == "buy":
            q.append({"id": r.id, "date": d, "qty": r.qty, "unit_cost": (value_aud + fees_aud) / r.qty})
            continue
        unit_proceeds = (value_aud - fees_aud) / r.qty
        remaining = r.qty
        while remaining > EPS:
            if not q:
                rows.append([fy_label(d), r.symbol, None, d, remaining, None, 0.0, remaining * unit_proceeds,
                             remaining * unit_proceeds, False, None, r.id,
                             "No matching purchase found: check records"])
                break
            p = q[0]
            take = min(p["qty"], remaining)
            cost, proceeds = take * p["unit_cost"], take * unit_proceeds
            rows.append([fy_label(d), r.symbol, p["date"], d, take, (d - p["date"]).days, cost, proceeds,
                         proceeds - cost, discount_eligible(p["date"], d), p["id"], r.id, ""])
            p["qty"] -= take
            remaining -= take
            if p["qty"] <= EPS:
                q.popleft()
    return pd.DataFrame(rows, columns=cols)


def open_parcels(trades: pd.DataFrame) -> pd.DataFrame:
    """Shares still held, with their AUD cost base (needed for future years)."""
    if trades.empty:
        return pd.DataFrame(columns=["symbol", "acquired", "qty", "cost_base_aud"])
    t = trades.sort_values(["executed_at_utc", "id"])
    parcels: dict[str, deque] = {}
    for r in t.itertuples():
        q = parcels.setdefault(r.symbol, deque())
        if r.side == "buy":
            unit = (r.qty * r.price_usd + (r.fees_usd or 0)) * r.aud_per_usd / r.qty
            q.append([r.trade_date_au, r.qty, unit])
        else:
            rem = r.qty
            while rem > EPS and q:
                take = min(q[0][1], rem)
                q[0][1] -= take
                rem -= take
                if q[0][1] <= EPS:
                    q.popleft()
    rows = [[s, d, qty, qty * u] for s, q in parcels.items() for d, qty, u in q if qty > EPS]
    return pd.DataFrame(rows, columns=["symbol", "acquired", "qty", "cost_base_aud"])


def fy_summary(events: pd.DataFrame, income: pd.DataFrame) -> pd.DataFrame:
    fys = set(events["fy"]) if not events.empty else set()
    if not income.empty:
        income = income.assign(fy=income["date"].map(lambda s: fy_label(date.fromisoformat(s))),
                               amount_aud=income["amount_usd"] * income["aud_per_usd"])
        fys |= set(income["fy"])
    rows, carried = [], 0.0
    for fy in sorted(fys):
        e = events[events["fy"] == fy] if not events.empty else events
        gains = e[e["gain_aud"] > 0]
        losses = -e.loc[e["gain_aud"] < 0, "gain_aud"].sum() if not e.empty else 0.0
        disc = gains.loc[gains["discount_eligible"].astype(bool), "gain_aud"].sum() if not gains.empty else 0.0
        nondisc = gains["gain_aud"].sum() - disc if not gains.empty else 0.0
        available_losses = losses + carried
        use_nd = min(available_losses, nondisc)
        use_d = min(available_losses - use_nd, disc)
        net = (nondisc - use_nd) + (disc - use_d) * 0.5
        carried_out = available_losses - use_nd - use_d
        inc = income[income["fy"] == fy] if not income.empty else income
        div = inc.loc[inc["kind"] == "dividend", "amount_aud"].sum() if not inc.empty else 0.0
        wht = -inc.loc[inc["kind"] == "withholding", "amount_aud"].sum() if not inc.empty else 0.0
        fees = -inc.loc[inc["kind"] == "fee", "amount_aud"].sum() if not inc.empty else 0.0
        rows.append({
            "Financial year": fy,
            "Total capital gains (gross) AUD": gains["gain_aud"].sum() if not gains.empty else 0.0,
            "  of which discount-eligible (held 12m+) AUD": disc,
            "Capital losses this year AUD": losses,
            "Net capital losses brought forward AUD": carried,
            "NET CAPITAL GAIN (Item 18) AUD": net,
            "Net capital losses carried forward AUD": carried_out,
            # Alpaca reports DIV gross and withholding (DIVNRA/DIVFT) as separate negative entries
            "Foreign dividends gross AUD (Item 20)": div,
            "Foreign tax withheld AUD (foreign income tax offset)": wht,
            "Other broker fees AUD": fees,
        })
        carried = carried_out
    return pd.DataFrame(rows)
