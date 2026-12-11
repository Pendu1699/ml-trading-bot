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
