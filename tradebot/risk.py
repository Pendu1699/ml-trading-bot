"""Safety limits: kill switch, daily loss limit, max drawdown halt. State saved to data/state.json."""
from __future__ import annotations

import json
from datetime import date

from .config import KILL_SWITCH, STATE_FILE, Settings, ensure_dirs


class State:
    def __init__(self, path=STATE_FILE):
        self.path = path
        self.data = json.loads(path.read_text()) if path.exists() else {}

    def mode(self, mode: str) -> dict:
        return self.data.setdefault(mode, {})

    def save(self) -> None:
        ensure_dirs()
        self.path.write_text(json.dumps(self.data, indent=2, default=str))


def check(account: dict, s: Settings, state: State) -> tuple[bool, str]:
    """Return (ok_to_trade, reason)."""
    if KILL_SWITCH.exists():
        return False, f"Kill switch file {KILL_SWITCH.name} exists. Delete it to resume."
    st = state.mode(s.mode)
    if st.get("halted"):
        return False, f"HALTED: {st['halted']}  (run `python -m tradebot reset-halt` after reviewing)"
    if account.get("trading_blocked") or account.get("account_blocked"):
        return False, "Broker reports the account is blocked."

    equity = float(account["equity"])
    last_equity = float(account.get("last_equity") or equity)
    if last_equity > 0 and equity / last_equity - 1 <= -s.max_daily_loss_pct:
        return False, f"Daily loss limit hit ({equity / last_equity - 1:.1%}). No trading today."

    tracked = min(equity, s.max_capital_usd)
    peak = max(float(st.get("peak_equity", 0)), tracked)
    st["peak_equity"] = peak
    if peak > 0 and tracked / peak - 1 <= -s.max_drawdown_pct:
        st["halted"] = f"{date.today()}: drawdown {tracked / peak - 1:.1%} from peak ${peak:.2f}"
        state.save()
        return False, st["halted"]
    state.save()
    return True, "ok"


# ---------------------------------------------------------------------------
# NO-DEBT GUARANTEES
# The bot only ever: buys with cash it already has, and sells shares it already
# owns. It never borrows (margin), never short-sells, never trades options.
# With long-only cash trades the most you can lose is what you put in.
# ---------------------------------------------------------------------------

class SafetyError(RuntimeError):
    pass


def preflight(account: dict, positions: dict, open_orders: list, mode: str) -> tuple[list[str], list[str]]:
    """Return (blocking_problems, warnings). Any blocking problem = no trading."""
    problems, warnings = [], []
    if float(account.get("cash", 0)) < 0:
        problems.append(f"Cash is negative (${float(account['cash']):.2f}): the account is borrowing. Not trading.")
    shorts = [s for s, p in positions.items() if float(p["qty"]) < 0]
    if shorts:
        problems.append(f"Short positions found {shorts}: the bot never shorts. Fix manually.")
    if open_orders:
        problems.append(f"{len(open_orders)} order(s) still waiting to fill: not placing more until they do.")
    risky = []
    if str(account.get("multiplier", "1")) != "1":
        risky.append(f"margin borrowing (multiplier {account.get('multiplier')}x)")
    if account.get("shorting_enabled"):
        risky.append("shorting enabled")
    if risky:
        msg = "Account allows " + " and ".join(risky) + ". Run `python -m tradebot secure-account` to switch it off."
        (problems if mode == "live" else warnings).append(msg)
    return problems, warnings


def plan_orders(targets: dict, held: dict, capital: float, min_trade: float, drift_band_pct: float):
    """Pure order planner with hard checks. Returns (sells, buys) of (symbol, kind, usd)."""
    band = max(min_trade, drift_band_pct * capital)
    sells, buys = [], []
    for sym in sorted(set(targets) | set(held)):
        target = max(0.0, targets.get(sym, 0.0)) * capital
        cur = max(0.0, held.get(sym, 0.0))
        diff = target - cur
        if target == 0 and cur > 0:
            sells.append((sym, "close", cur))
        elif abs(diff) >= band:
            if diff > 0:
                buys.append((sym, "buy", diff))
            elif -diff >= 0.98 * cur:
                sells.append((sym, "close", cur))
            else:
                sells.append((sym, "sell", -diff))  # never more than we own

    for sym, kind, amt in sells:
        if amt > held.get(sym, 0.0) + 1e-6:
            raise SafetyError(f"Refusing to sell ${amt:.2f} of {sym}: only ${held.get(sym, 0):.2f} owned")
    after = sum(held.values()) - sum(a for _, _, a in sells) + sum(a for _, _, a in buys)
    if after > capital * 1.01 + 0.01:
        raise SafetyError(f"Plan would hold ${after:.2f}, above the ${capital:.2f} limit")
    return sells, buys
