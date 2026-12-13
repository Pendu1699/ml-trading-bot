import pytest

from tradebot.config import HARD_MAX_CAPITAL_USD, Settings
from tradebot.risk import SafetyError, plan_orders, preflight

ACCT_OK = {"cash": "500", "multiplier": "1", "shorting_enabled": False}


def test_env_cannot_raise_capital_above_hard_limit(monkeypatch):
    monkeypatch.setenv("MAX_CAPITAL_USD", "1000000")
    assert Settings().max_capital_usd == HARD_MAX_CAPITAL_USD


def test_plan_never_exceeds_capital_and_never_oversells():
    sells, buys = plan_orders({"A": 1 / 3, "B": 1 / 3, "C": 1 / 3}, {}, 500, 2, 0.05)
    assert sells == [] and sum(a for _, _, a in buys) <= 500.01
    # target lower than holding: sell only part, never more than owned
    sells, buys = plan_orders({"A": 0.1}, {"A": 200.0}, 500, 2, 0.05)
    assert sells == [("A", "sell", 150.0)]
    # target zero: close the position (sell exactly what we own)
    sells, _ = plan_orders({}, {"A": 80.0}, 500, 2, 0.05)
    assert sells == [("A", "close", 80.0)]


def test_plan_rejects_bad_targets():
    with pytest.raises(SafetyError):
        plan_orders({"A": 2.0}, {}, 500, 2, 0.05)  # 200% of capital
    sells, buys = plan_orders({"A": -1.0}, {}, 500, 2, 0.05)  # negative = no short
    assert sells == [] and buys == []


def test_preflight_blocks_debt_shorts_and_pending_orders():
    assert preflight(ACCT_OK, {}, [], "live") == ([], [])
    probs, _ = preflight({**ACCT_OK, "cash": "-5"}, {}, [], "paper")
    assert any("negative" in p.lower() for p in probs)
    probs, _ = preflight(ACCT_OK, {"A": {"qty": "-1"}}, [], "paper")
    assert any("short" in p.lower() for p in probs)
    probs, _ = preflight(ACCT_OK, {}, [{"id": "x"}], "paper")
    assert any("waiting to fill" in p for p in probs)


def test_margin_account_blocks_live_but_only_warns_on_paper():
    margin = {**ACCT_OK, "multiplier": "2", "shorting_enabled": True}
    probs, warns = preflight(margin, {}, [], "live")
    assert probs and not warns
    probs, warns = preflight(margin, {}, [], "paper")
    assert warns and not probs
