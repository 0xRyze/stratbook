import time

import pytest

from strat import secrets, signals, state, trader
from strat.adapters import fake

RISK = {"risk_per_trade_pct": 1.0, "max_leverage": 1.0, "allow_short": True}


@pytest.fixture(autouse=True)
def no_keychain(monkeypatch):
    store = {}
    monkeypatch.setattr(secrets, "save", lambda n, s: store.__setitem__(n, s))
    monkeypatch.setattr(secrets, "load", lambda n: store.get(n))
    monkeypatch.setattr(secrets, "delete", lambda n: store.pop(n, None))
    return store


@pytest.fixture
def t():
    fake.reset(balance=10_000, prices={"BTCUSDT": 60_000.0})
    tr = trader.Trader(state.load_config())
    tr.add_connection("test", {"kind": "fake", "testnet": True}, {"api_key": "k", "secret": "s"})
    return tr


def sig(action="long", stop=59_400.0, target=61_200.0, bar_ts=None, symbol="BTCUSDT", strategy="s1"):
    bar_ts = bar_ts or (int(time.time()) - 30) * 1000
    return signals.make(strategy, "0.1.0", symbol, 60_000, "1m", bar_ts, action, 60_000.0, stop, target, "test")


def test_signal_standard_shape():
    s = sig()
    assert s["spec"] == "stratbook.signal/v1" and s["action"] == "enter_long"
    assert s["id"].endswith(":enter_long") and s["expires_at"] > s["created_at"]
    assert sig("flat")["stop"] is None


def test_off_mode_never_trades(t):
    assert t.handle_signal(sig(), {"connection": "test", "mode": "off"}, RISK) is None
    assert fake.BOOK["orders"] == []


def test_auto_mode_opens_with_stop_on_exchange_and_risk_sizing(t):
    ev = t.handle_signal(sig(), {"connection": "test", "mode": "auto"}, RISK)
    assert ev["event"] == "opened" and ev["side"] == "long"
    # risk budget: min(1% of 10k, max 100) = $100 / $600 stop distance = 0.1666 BTC,
    # but the position cap max_notional_usd $5,000 / $60,000 = 0.0833 BTC wins (rounded down)
    assert ev["qty"] == 0.083
    assert ("stop", "BTCUSDT", 59_400.0) in fake.BOOK["orders"]
    assert "test:BTCUSDT" in t.positions()


def test_exit_signal_closes_and_records_pnl(t):
    t.handle_signal(sig(), {"connection": "test", "mode": "auto"}, RISK)
    fake.BOOK["prices"]["BTCUSDT"] = 60_600.0
    ev = t.handle_signal(sig("flat"), {"connection": "test", "mode": "auto"}, RISK)
    assert ev["event"] == "closed" and ev["pnl"] == pytest.approx(0.083 * 600)
    assert t.positions() == {}


def test_ask_mode_waits_for_approval(t):
    a = t.handle_signal(sig(), {"connection": "test", "mode": "ask"}, RISK)
    assert a["status"] == "pending" and fake.BOOK["orders"] == []
    assert [x["id"] for x in t.approvals()] == [a["id"]]
    ev = t.decide(a["id"], True)
    assert ev["event"] == "opened"
    with pytest.raises(trader.TradeError):
        t.decide(a["id"], True)  # cannot approve twice


def test_skip_and_expiry(t):
    a = t.handle_signal(sig(), {"connection": "test", "mode": "ask"}, RISK)
    t.decide(a["id"], False)
    assert fake.BOOK["orders"] == []
    old = sig(bar_ts=(int(time.time()) - 600) * 1000)  # expired signal
    assert t.handle_signal(old, {"connection": "test", "mode": "auto"}, RISK)["event"] == "skipped"


def test_risk_limits_reject(t):
    t.cfg["limits"]["allowed_symbols"] = ["ETHUSDT"]
    ev = t.handle_signal(sig(), {"connection": "test", "mode": "auto"}, RISK)
    assert ev["event"] == "rejected" and "allowed symbols" in ev["reasons"][0]


def test_failed_stop_means_no_position(t):
    fake.BOOK["fail_stop"] = True
    ev = t.handle_signal(sig(), {"connection": "test", "mode": "auto"}, RISK)
    assert ev["event"] == "failed" and ev["protection"] is True
    assert t.positions() == {} and fake.BOOK["positions"] == {}


def test_other_strategy_cannot_stack_on_same_symbol(t):
    t.handle_signal(sig(strategy="a"), {"connection": "test", "mode": "auto"}, RISK)
    ev = t.handle_signal(sig(strategy="b"), {"connection": "test", "mode": "auto"}, RISK)
    assert ev["event"] == "rejected" and "already has a position" in ev["reasons"][0]


def test_flip_closes_then_opens(t):
    t.handle_signal(sig(), {"connection": "test", "mode": "auto"}, RISK)
    ev = t.handle_signal(sig("short", stop=60_600.0, target=58_800.0, bar_ts=(int(time.time()) - 20) * 1000),
                         {"connection": "test", "mode": "auto"}, RISK)
    assert ev["event"] == "opened" and ev["side"] == "short"
    assert [o[0] for o in fake.BOOK["orders"]].count("close") == 1


def test_exchange_stop_hit_is_detected(t):
    t.handle_signal(sig(), {"connection": "test", "mode": "auto"}, RISK)
    fake.BOOK["positions"].clear()  # the exchange's stop fired
    fake.BOOK["prices"]["BTCUSDT"] = 59_300.0
    assert t.reconcile() == []
    closed = [e for e in trader.journal() if e["event"] == "closed"][0]
    assert closed["reason"] == "stop-loss hit at the exchange" and closed["pnl"] < 0


def test_kill_switch_closes_everything_and_blocks_entries(t):
    t.handle_signal(sig(), {"connection": "test", "mode": "auto"}, RISK)
    res = t.kill(True)
    assert len(res["closed"]) == 1 and t.positions() == {}
    ev = t.handle_signal(sig(bar_ts=(int(time.time()) - 10) * 1000), {"connection": "test", "mode": "auto"}, RISK)
    assert ev["event"] == "rejected" and "kill switch" in ev["reasons"][0]


def test_connection_is_tested_before_saving_and_keys_not_in_files(t, no_keychain):
    import json
    conns = json.dumps(state.read_json(trader.CONNECTIONS, {}))
    assert "api_key" not in conns and '"s"' not in conns and no_keychain["test"]["secret"] == "s"


def test_trade_signal_rejected_when_below_min_size(t):
    t.cfg["limits"]["max_risk_per_trade_usd"] = 0.01
    ev = t.handle_signal(sig(), {"connection": "test", "mode": "auto"}, RISK)
    assert ev["event"] == "rejected" and "minimum size" in " ".join(ev["reasons"])


def test_leftover_stop_and_target_are_cancelled_after_exchange_stop(t):
    t.handle_signal(sig(), {"connection": "test", "mode": "auto"}, RISK)
    assert any(o[0] == "stop" for o in fake.BOOK["orders"])
    fake.BOOK["positions"].clear()  # the stop fired at the exchange
    t.reconcile()
    assert "BTCUSDT" in fake.BOOK["cleanups"]
    assert not any(o[0] in ("stop", "target") for o in fake.BOOK["orders"])


def test_close_cancels_protective_orders(t):
    t.handle_signal(sig(), {"connection": "test", "mode": "auto"}, RISK)
    t.handle_signal(sig("flat"), {"connection": "test", "mode": "auto"}, RISK)
    assert not any(o[0] == "stop" for o in fake.BOOK["orders"])


def test_hint_when_practice_keys_used_with_practice_off(monkeypatch):
    from strat import adapters

    class Bad(adapters.BaseAdapter):
        def check(self):
            raise adapters.AdapterError('binanceusdm {"code":-2008,"msg":"Invalid Api-Key ID."}')
    monkeypatch.setattr(adapters, "build", lambda c, s: Bad(c, s))
    tr = trader.Trader(state.load_config())
    with pytest.raises(trader.TradeError, match="practice with fake money"):
        tr.add_connection("x", {"kind": "ccxt", "exchange": "binanceusdm", "testnet": False}, {"api_key": "k"})
