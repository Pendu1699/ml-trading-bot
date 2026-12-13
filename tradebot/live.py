"""Daily runner: sync records -> safety checks -> (monthly) new targets -> trade toward targets -> Excel."""
from __future__ import annotations

import os
import subprocess
from datetime import date


from .broker import AlpacaBroker
from .config import ROOT, Settings
from .data import load_prices
from .excel_report import build_report, export_paper_log
from .features import build_panel
from .fx import FxRates
from .ledger import Ledger
from .model import load_model, model_age_days, predict_date, train_final
from .portfolio import pick_weights
from .risk import State, check, plan_orders, preflight
from .strategies import add_strategy_scores


def git_commit() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:
        return "unknown"


def sync_and_report(broker: AlpacaBroker, ledger: Ledger, fx: FxRates, mode: str) -> None:
    n = ledger.sync_alpaca(broker.activities(), mode, fx)
    path = build_report(ledger, mode)
    if mode == "paper":
        export_paper_log(ledger, ROOT / "records" / "paper")
    print(f"Records synced ({n} new). Excel updated: {path}")


def compute_targets(s: Settings) -> tuple[dict, dict]:
    prices = load_prices(s.all_tickers, s.history_start, refresh=True)
    panel = add_strategy_scores(build_panel(prices, s.benchmark, s.horizon_days))
    last = panel.index.get_level_values("date").max()
    rows = panel.xs(last, level="date")
    risk_on = bool(rows["mkt_px_sma200"].iloc[0] > 0) if rows["mkt_px_sma200"].notna().any() else True
    info = {"signal_date": str(last.date()), "risk_on": risk_on,
            "strategy_scores": rows[[c for c in rows.columns if c.startswith("strat_")]].round(3).to_dict("index")}

    if s.live_strategy == "ml":
        bundle = load_model()
        if bundle is None or model_age_days(bundle) > s.model_max_age_days:
            print("Training ML model on all history...")
            bundle = train_final(panel, s)
        probs = predict_date(panel, bundle, last).droplevel("date")
        info["ml_probabilities"] = probs.round(4).to_dict()
        info["model_trained_at"] = bundle["trained_at"]
        w = pick_weights(probs, s, risk_on, s.prob_threshold)
    else:
        col = f"strat_{s.live_strategy}"
        if col not in rows:
            raise SystemExit(f"Unknown LIVE_STRATEGY {s.live_strategy!r}")
        w = pick_weights(rows[col], s, risk_on, 0.0)
    targets = {t: round(float(v), 4) for t, v in w.items() if v > 0}
    return targets, info


def run(s: Settings, force: bool = False, dry_run: bool = False) -> None:
    broker = AlpacaBroker(s)
    ledger, fx, state = Ledger(), FxRates(), State()
    if float(os.getenv("MAX_CAPITAL_USD", "0") or 0) > s.max_capital_usd:
        print(f"NOTE: MAX_CAPITAL_USD is above the hard limit; capped at ${s.max_capital_usd:.0f}")
    print(f"=== {s.mode.upper()} mode | strategy={s.live_strategy} | cap=${s.max_capital_usd:.2f} ===")
    sync_and_report(broker, ledger, fx, s.mode)

    acct = broker.account()
    ok, reason = check(acct, s, state)
    if not ok:
        print(f"NOT TRADING: {reason}")
        return

    st = state.mode(s.mode)
    last = st.get("targets_date")
    every = round(s.rebalance_days * 7 / 5)  # trading days -> calendar days
    due = force or not last or (date.today() - date.fromisoformat(last)).days >= every
    if due:
        targets, info = compute_targets(s)
        st.update(targets=targets, targets_date=date.today().isoformat(), targets_info=info)
        state.save()
        print(f"New targets: {targets or 'all cash'}")
    targets = st.get("targets", {})
    info = st.get("targets_info", {})

    equity = float(acct["equity"])
    capital = min(equity, s.max_capital_usd)
    positions = broker.positions()
    problems, warnings = preflight(acct, positions, broker.open_orders(), s.mode)
    for w in warnings:
        print(f"WARNING: {w}")
    if problems:
        for p in problems:
            print(f"NOT TRADING: {p}")
        return
    held = {sym: float(p["market_value"]) for sym, p in positions.items() if sym in s.universe}
    sells, buys = plan_orders(targets, held, capital, s.min_trade_usd, s.drift_band_pct)

    print(f"Equity ${equity:.2f}, capital used ${capital:.2f}, holdings {({k: round(v, 2) for k, v in held.items()})}")
    if not sells and not buys:
        print("Portfolio already on target. Nothing to trade.")
        return
    for o in sells + buys:
        print(f"  plan: {o[1]:5s} {o[0]:5s} ${o[2]:.2f}")
    if dry_run:
        print("Dry run: no orders sent.")
        return

    clock = broker.clock()
    if not clock.get("is_open"):
        print(f"Market closed: orders will queue for the next open ({clock.get('next_open')}).")

    submitted = []
    for sym, kind, amt in sells:
        o = broker.close_position(sym) if kind == "close" else broker.submit_notional(sym, "sell", amt)
        submitted.append({"symbol": sym, "action": kind, "usd": round(amt, 2), "order_id": o.get("id")})
    if clock.get("is_open") and submitted:
        broker.wait_for([x["order_id"] for x in submitted if x["order_id"]])

    # Buy only with real cash (never buying power / margin), and never past the capital limit
    cash = float(broker.account().get("cash", 0))
    room = capital - (sum(held.values()) - sum(a for _, _, a in sells))
    budget = max(0.0, min(cash, room) * 0.99)
    total_buy = sum(a for _, _, a in buys)
    scale = min(1.0, budget / total_buy) if total_buy else 0.0
    for sym, _, amt in buys:
        amt = round(amt * scale, 2)
        if amt < max(1.0, s.min_trade_usd):  # Alpaca fractional minimum is $1
            continue
        o = broker.submit_notional(sym, "buy", amt)
        submitted.append({"symbol": sym, "action": "buy", "usd": amt, "order_id": o.get("id")})

    ledger.add_decision(s.mode, s.live_strategy, info.get("model_trained_at", ""), git_commit(),
                        {"targets": targets, "orders": submitted, "capital": capital, **info})
    ledger.commit()
    print(f"Submitted {len(submitted)} orders.")
    if clock.get("is_open"):
        broker.wait_for([x["order_id"] for x in submitted if x["order_id"]])
    sync_and_report(broker, ledger, fx, s.mode)


def status(s: Settings) -> None:
    broker = AlpacaBroker(s)
    a = broker.account()
    print(f"Mode: {s.mode} | equity ${float(a['equity']):.2f} | cash ${float(a['cash']):.2f} | status {a['status']}")
    for sym, p in broker.positions().items():
        print(f"  {sym:6s} qty {float(p['qty']):.6f}  value ${float(p['market_value']):.2f}  "
              f"P/L ${float(p['unrealized_pl']):.2f}")
    print(f"Margin multiplier {a.get('multiplier')}x | shorting enabled: {a.get('shorting_enabled')} | "
          f"open orders: {len(broker.open_orders())} | bot capital cap ${s.max_capital_usd:.0f}")
    st = State().mode(s.mode)
    print(f"Targets ({st.get('targets_date', 'never')}): {st.get('targets', {})}")
    if st.get("halted"):
        print(f"HALTED: {st['halted']}")

