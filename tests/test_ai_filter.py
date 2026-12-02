import json
import subprocess
import time

import pytest

from strat import ai_filter, secrets, signals, state, trader
from strat.adapters import fake

RISK = {"risk_per_trade_pct": 1.0, "max_leverage": 1.0, "allow_short": True}


@pytest.fixture(autouse=True)
def no_keychain(monkeypatch):
    store = {}
    monkeypatch.setattr(secrets, "save", lambda n, s: store.__setitem__(n, s))
    monkeypatch.setattr(secrets, "load", lambda n: store.get(n))
    monkeypatch.setattr(secrets, "delete", lambda n: store.pop(n, None))


@pytest.fixture
def t():
    fake.reset(balance=10_000, prices={"BTCUSDT": 60_000.0})
    tr = trader.Trader(state.load_config())
    tr.add_connection("test", {"kind": "fake", "testnet": True}, {"api_key": "k"})
    return tr


def sig(action="long"):
    return signals.make("s1", "0.1.0", "BTCUSDT", 60_000, "1m", (int(time.time()) - 30) * 1000, action,
                        60_000.0, 59_400.0, 61_200.0, "test")


def verdict(decision, **kw):
    return {"decision": decision, "reason": f"because {decision}", "confidence": "high", "news_checked": True,
            "model": "claude-sonnet", "cost_usd": 0.03, "duration_s": 4.0, "error": None, **kw}


AUTO_AI = {"connection": "test", "mode": "auto", "ai_filter": True}


def test_approve_trades_full_size(t):
    ev = t.handle_signal(sig(), AUTO_AI, RISK, review=lambda s: verdict("approve"))
    assert ev["event"] == "opened" and ev["qty"] == 0.083 and ev["ai"]["decision"] == "approve"
    assert ai_filter.reviews()[0]["outcome"] == "approved"


def test_half_trades_half_size(t):
    ev = t.handle_signal(sig(), AUTO_AI, RISK, review=lambda s: verdict("half"))
    assert ev["event"] == "opened" and ev["qty"] == 0.041  # 0.0833 / 2 rounded down


def test_veto_places_nothing(t):
    ev = t.handle_signal(sig(), AUTO_AI, RISK, review=lambda s: verdict("veto"))
    assert ev["event"] == "vetoed" and fake.BOOK["orders"] == []
    assert ai_filter.reviews()[0]["outcome"] == "vetoed"


def test_failure_skips_by_default(t):
    ev = t.handle_signal(sig(), AUTO_AI, RISK, review=lambda s: verdict(None, error="no answer within 120 seconds"))
    assert ev["event"] == "skipped" and "could not answer" in ev["reason"] and fake.BOOK["orders"] == []


def test_failure_can_trade_if_configured(t):
    t.cfg["ai_filter"]["on_failure"] = "trade"
    ev = t.handle_signal(sig(), AUTO_AI, RISK, review=lambda s: verdict(None, error="offline"))
    assert ev["event"] == "opened"


def test_exits_are_never_reviewed(t):
    t.handle_signal(sig(), AUTO_AI, RISK, review=lambda s: verdict("approve"))
    calls = []
    ev = t.handle_signal(sig("flat"), AUTO_AI, RISK, review=lambda s: calls.append(1) or verdict("veto"))
    assert ev["event"] == "closed" and calls == []


def test_filter_off_means_no_review(t):
    calls = []
    t.handle_signal(sig(), {"connection": "test", "mode": "auto", "ai_filter": False}, RISK,
                    review=lambda s: calls.append(1) or verdict("veto"))
    assert calls == []


def test_risk_rejection_happens_before_paying_for_a_review(t):
    t.cfg["limits"]["allowed_symbols"] = ["ETHUSDT"]
    calls = []
    ev = t.handle_signal(sig(), AUTO_AI, RISK, review=lambda s: calls.append(1) or verdict("approve"))
    assert ev["event"] == "rejected" and calls == []


def test_ask_mode_shows_the_ai_verdict(t):
    a = t.handle_signal(sig(), {"connection": "test", "mode": "ask", "ai_filter": True}, RISK,
                        review=lambda s: verdict("half"))
    assert a["status"] == "pending" and a["order"]["ai"]["decision"] == "half" and a["order"]["qty"] == 0.041


def test_review_command_is_locked_down(monkeypatch):
    seen = {}

    def runner(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        out = {"structured_output": {"decision": "veto", "reason": "hack news", "confidence": "high",
                                     "news_checked": True}, "total_cost_usd": 0.02,
               "modelUsage": {"claude-sonnet-5-5": {}}, "is_error": False}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")
    candles = [{"ts": i * 60_000, "open": 100, "high": 101, "low": 99, "close": 100 + i % 3, "volume": 1}
               for i in range(100)]
    sig4h = signals.make("s1", "0.1.0", "BTCUSDT", 14_400_000, "4h", (int(time.time()) - 30) * 1000, "long",
                         60_000.0, 59_400.0, 61_200.0, "test")  # slow strategy: news search on
    v = ai_filter.review(sig4h, None, candles, {"open_positions": 0}, state.load_config(), runner=runner)
    assert v["decision"] == "veto" and v["model"] == "claude-sonnet-5-5" and v["cost_usd"] == 0.02
    cmd = seen["cmd"]
    for flag in ("--strict-mcp-config", "--no-session-persistence", "--json-schema", "--max-budget-usd"):
        assert flag in cmd
    assert cmd[cmd.index("--tools") + 1] == "WebSearch,WebFetch"
    assert cmd[cmd.index("--model") + 1] == "sonnet"
    assert cmd[cmd.index("--setting-sources") + 1] == "local"
    assert seen["kw"]["timeout"] == 120 and seen["kw"]["cwd"].endswith("reviewer")


def test_review_failures_never_raise():
    def boom(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)
    v = ai_filter.review(sig(), None, [], {}, state.load_config(), runner=boom)
    assert v["decision"] is None and "no answer" in v["error"]


def test_stats_score_vetoes_by_simulated_outcome():
    rows = [{"strategy": "s1", "symbol": "BTCUSDT", "bar_ts": 0, "decision": "veto", "cost_usd": 0.03},
            {"strategy": "s1", "symbol": "BTCUSDT", "bar_ts": 120_000, "decision": "approve", "cost_usd": 0.03},
            {"strategy": "s1", "symbol": "BTCUSDT", "bar_ts": 999_000, "decision": "approve", "cost_usd": 0.03}]
    sims = {"s1:BTCUSDT": [{"entry_ts": 60_000, "r": -1.0}, {"entry_ts": 180_000, "r": 1.5}]}
    st = ai_filter.stats(rows, sims, {"s1:BTCUSDT": 60_000})
    assert st["veto"] == 1 and st["vetoed_r"] == -1.0 and st["approved_r"] == 1.5 and st["pending"] == 1


# ---- regression: the 20:31 incident (AI review delay + thin book + two entries at once) ----

def short_sig(symbol="BTCUSDT", ref=59_590.0, stop=59_716.0, target=59_361.0):
    return signals.make("fast", "0.1.0", symbol, 60_000, "1m", (int(time.time()) - 20) * 1000, "short",
                        ref, stop, target, "EMA cross")


def test_price_running_away_during_review_skips_the_trade(t):
    fake.BOOK["prices"]["BTCUSDT"] = 59_590.0

    def slow_review(s):  # while Claude thinks, price drops ~$180 (as it did at 20:31)
        fake.BOOK["prices"]["BTCUSDT"] = 59_410.0
        return verdict("approve")
    ev = t.handle_signal(short_sig(), AUTO_AI, RISK, review=slow_review)
    assert ev["event"] == "skipped" and "stale" in ev["reason"]  # moved 143% of the stop distance
    assert fake.BOOK["orders"] == []


def test_drift_beyond_half_the_stop_distance_is_stale(t):
    fake.BOOK["prices"]["BTCUSDT"] = 59_590.0

    def slow_review(s):
        fake.BOOK["prices"]["BTCUSDT"] = 59_500.0  # moved $90 of a $126 stop distance (71%)
        return verdict("approve")
    ev = t.handle_signal(short_sig(target=None), AUTO_AI, RISK, review=slow_review)
    assert ev["event"] == "skipped" and "stale" in ev["reason"]


def test_second_entry_is_sized_from_free_margin_not_total(t):
    fake.reset(balance=5_000, prices={"BTCUSDT": 59_590.0, "ETHUSDT": 1_666.0})
    a = t.handle_signal(short_sig(), {"connection": "test", "mode": "auto"}, {**RISK, "risk_per_trade_pct": 0.5})
    assert a["event"] == "opened" and a["qty"] * a["entry"] <= 5_000 * 0.95 + 1
    b = t.handle_signal(short_sig("ETHUSDT", ref=1_666.0, stop=1_672.0, target=1_657.0),
                        {"connection": "test", "mode": "auto"}, {**RISK, "risk_per_trade_pct": 0.5})
    # before the fix: sized from the full $5,000 and the exchange answered "Margin is insufficient"
    assert b["event"] in ("opened", "rejected")
    assert "Margin is insufficient" not in json.dumps(b)
    if b["event"] == "opened":
        assert b["qty"] * b["entry"] <= fake.FakeAdapter({}, {}).free_margin("ETHUSDT") + b["qty"] * b["entry"] + 1


def test_bad_fill_beyond_slippage_limit_opens_nothing(t):
    fake.BOOK["fill_slippage_pct"] = 0.35  # thin book: best price is 0.35% away; limit is 0.2%
    ev = t.handle_signal(sig(), {"connection": "test", "mode": "auto"}, RISK)
    assert ev["event"] == "skipped" and "slippage" in ev["reason"] and t.positions() == {}


def test_exchange_close_uses_real_fills_and_fees(t):
    fake.BOOK["prices"]["BTCUSDT"] = 59_590.0
    t.handle_signal(short_sig(target=None), {"connection": "test", "mode": "auto"}, RISK)
    pos = list(t.positions().values())[0]
    fake.BOOK["positions"].clear()                                   # stop fired at the exchange...
    fake.BOOK["exit_fills"]["BTCUSDT"] = {"price": 59_787.5, "qty": pos["qty"], "fee": 1.98}  # ...with slippage
    fake.BOOK["prices"]["BTCUSDT"] = 59_600.0                       # price came back before we looked
    t.reconcile()
    closed = [e for e in trader.journal() if e["event"] == "closed"][0]
    assert closed["exit"] == 59_787.5 and closed["estimated"] is False
    assert closed["reason"] == "stop-loss hit at the exchange"
    assert closed["pnl"] == pytest.approx((59_590.0 - 59_787.5) * pos["qty"] - 1.98, abs=0.01)


def test_approving_late_re_checks_the_market(t):
    fake.BOOK["prices"]["BTCUSDT"] = 59_590.0
    a = t.handle_signal(short_sig(), {"connection": "test", "mode": "ask"}, RISK)
    fake.BOOK["prices"]["BTCUSDT"] = 59_300.0  # you approve after the move is over
    ev = t.decide(a["id"], True)
    assert ev["event"] == "skipped" and fake.BOOK["orders"] == []


def test_no_news_search_on_fast_timeframes():
    cfg = state.load_config()
    assert ai_filter.news_search_for("1m", cfg) is False
    assert ai_filter.news_search_for("5m", cfg) is False
    assert ai_filter.news_search_for("15m", cfg) is True
    assert ai_filter.news_search_for("4h", cfg) is True
    seen = {}

    def runner(cmd, **kw):
        seen["cmd"] = cmd
        out = {"structured_output": {"decision": "approve", "reason": "ok", "confidence": "medium",
                                     "news_checked": False}, "total_cost_usd": 0.01, "is_error": False}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")
    ai_filter.review(sig(), None, [], {}, cfg, runner=runner)  # sig() is a 1m signal
    cmd = seen["cmd"]
    assert cmd[cmd.index("--tools") + 1] == "" and '"news_search": false' in cmd[2]
    assert cmd[cmd.index("--effort") + 1] == "low"  # fast timeframe: low effort
