import json

import pytest

from strat import dashboard, state


def test_activate_deactivate_roundtrip():
    dashboard.activate("donchian-breakout", "btcusdt")
    dashboard.activate("donchian-breakout", "BTCUSDT")  # no duplicates
    assert [(a["strategy"], a["symbol"]) for a in dashboard.load_active()] == [("donchian-breakout", "BTCUSDT")]
    dashboard.deactivate("donchian-breakout", "BTCUSDT")
    assert dashboard.load_active() == []


def test_activate_unknown_strategy():
    with pytest.raises(Exception):
        dashboard.activate("no-such-strategy", "BTCUSDT")


def test_evaluate_logs_each_signal_once(strategy_factory, candles):
    s = strategy_factory(body="p = candles[-1]['close']\n    return {'action': 'long', 'stop': p - 1, 'reason': 'x'}")
    cfg = state.load_config()
    item, new = dashboard.evaluate(s, "TESTUSDT", candles, cfg)
    assert item["state"] in ("LONG signal", "In LONG")
    _, again = dashboard.evaluate(s, "TESTUSDT", candles, cfg)
    assert again is None  # same bar never logged twice
    assert len(dashboard.signal_log()) <= 1


def test_live_message_updates_price_and_closes_candle(strategy_factory, candles, monkeypatch):
    s = strategy_factory(name="live-test", body="return {'action': 'hold'}")
    monkeypatch.setattr(dashboard.spec, "get", lambda name: s)
    state.write_json(dashboard.ACTIVE, [{"strategy": "live-test", "symbol": "TESTUSDT", "activated_at": 0}])
    live = dashboard.Live(state.load_config())
    live.candles[("TESTUSDT", "1h")] = list(candles)
    live._recompute("TESTUSDT", "1h")
    last = candles[-1]["ts"]
    k = {"s": "TESTUSDT", "i": "1h", "t": last + 3_600_000, "T": last + 7_200_000 - 1, "o": "1", "h": "2", "l": "0.5",
         "c": "1.5", "v": "10", "x": False}
    live._on_message(json.dumps({"data": {"E": 1, "k": k}}))
    assert live.items["live-test:TESTUSDT"]["price"] == 1.5
    k["x"] = True
    live._on_message(json.dumps({"data": {"E": 2, "k": k}}))
    assert live.candles[("TESTUSDT", "1h")][-1]["ts"] == last + 3_600_000


def _live_with(strategy_factory, candles, monkeypatch, body):
    s = strategy_factory(name="pend-test", body=body)
    monkeypatch.setattr(dashboard.spec, "get", lambda name: s)
    state.write_json(dashboard.ACTIVE, [{"strategy": "pend-test", "symbol": "TESTUSDT", "activated_at": 0}])
    live = dashboard.Live(state.load_config())
    live.candles[("TESTUSDT", "1h")] = list(candles)
    live._recompute("TESTUSDT", "1h")
    return live, live.items["pend-test:TESTUSDT"]


def _tick(live, ts, o, c):
    k = {"s": "TESTUSDT", "i": "1h", "t": ts, "T": ts + 3_599_999, "o": str(o), "h": str(max(o, c) + 1),
         "l": str(min(o, c) - 1), "c": str(c), "v": "1", "x": False}
    live._on_message(json.dumps({"data": {"E": ts + 5, "k": k}}))


def test_entry_signal_fills_at_next_candle_open(strategy_factory, candles, monkeypatch):
    live, item = _live_with(strategy_factory, candles, monkeypatch, "return {'action': 'hold'}")
    item["state"], item["open_trade"] = "LONG signal", None
    nxt = candles[-1]["ts"] + 3_600_000
    item["pending"] = {"kind": "entry", "side": "long", "at_ts": nxt, "stop": 1, "target": None}
    _tick(live, nxt, 123.0, 125.0)
    ot = live.items["pend-test:TESTUSDT"]["open_trade"]
    assert ot["just_entered"] and ot["entry"] == 123.0 and ot["side"] == "long"
    assert ot["unrealized_pct"] == round((125.0 - 123.0) / 123.0 * 100, 2)
    assert live.items["pend-test:TESTUSDT"]["pending"] is None


def test_exit_signal_records_last_exit(strategy_factory, candles, monkeypatch):
    live, item = _live_with(strategy_factory, candles, monkeypatch, "return {'action': 'hold'}")
    nxt = candles[-1]["ts"] + 3_600_000
    item["open_trade"] = {"side": "short", "entry": 110.0, "entry_ts": 0, "unrealized_pct": None}
    item["pending"] = {"kind": "exit", "side": "short", "at_ts": nxt}
    _tick(live, nxt, 100.0, 101.0)
    it = live.items["pend-test:TESTUSDT"]
    assert it["open_trade"] is None
    assert it["last_exit"]["exit"] == 100.0 and it["last_exit"]["pnl_pct"] == round(10 / 110 * 100, 2)


def test_evaluate_sets_pending_on_fresh_signal(strategy_factory, candles):
    s = strategy_factory(name="fresh", body=(
        "p = candles[-1]['close']\n    "
        "return {'action': 'long', 'stop': p - 5} if candles[-1]['ts'] == LAST else {'action': 'hold'}"),
        extra=f"LAST = {candles[-1]['ts']}")
    item, _ = dashboard.evaluate(s, "TESTUSDT", candles, state.load_config())
    assert item["state"] == "LONG signal"
    assert item["pending"] == {"kind": "entry", "side": "long", "at_ts": candles[-1]["ts"] + 3_600_000,
                               "stop": item["signal"]["stop"], "target": None}




def test_active_items_carry_no_backtest(strategy_factory, candles, monkeypatch):
    live, _ = _live_with(strategy_factory, candles, monkeypatch, "return {'action': 'hold'}")
    item = live.snapshot()["active"][0]
    assert not set(dashboard.BACKTEST_FIELDS) & set(item)
    assert {"price", "state", "signal", "open_trade"} <= set(item)


def test_http_requires_local_host_and_token(monkeypatch):
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer
    live = dashboard.Live(state.load_config())
    handler = type("H", (dashboard._Handler,), {"live": live, "token": "tok123", "port": 0})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    handler.port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{handler.port}"

    def post(path, token=None, host=None):
        req = urllib.request.Request(base + path, data=b'{"on": false}', method="POST")
        if token:
            req.add_header("X-Stratbook-Token", token)
        if host:
            req.add_header("Host", host)
        try:
            return urllib.request.urlopen(req).status
        except urllib.error.HTTPError as e:
            return e.code

    assert post("/api/kill") == 403                         # no token
    assert post("/api/kill", token="wrong") == 403
    assert post("/api/kill", token="tok123", host="evil.example:80") == 403  # DNS rebinding
    assert post("/api/kill", token="tok123") == 200
    page = urllib.request.urlopen(base + "/").read().decode()
    assert 'name="stratbook-token" content="tok123"' in page
    srv.shutdown()


def test_page_token_survives_restart():
    first = dashboard._page_token()
    assert len(first) >= 32
    assert dashboard._page_token() == first  # same token after a "restart"
    import os, stat
    mode = stat.S_IMODE(os.stat(state.home() / "page-token").st_mode)
    assert mode == 0o600


def test_trade_settings_from_claude(monkeypatch):
    from strat import trader
    state.write_json(trader.CONNECTIONS, {"demo": {"kind": "fake", "exchange": "binanceusdm", "testnet": True}})
    dashboard.activate("donchian-breakout", "BTCUSDT")
    res = dashboard.set_trade_settings("donchian-breakout", "BTCUSDT", None, "ask", source="claude")
    assert res["connection"] == "demo" and res["mode"] == "ask" and res["real_money"] is False
    assert dashboard.load_active()[0]["trade"] == {"connection": "demo", "mode": "ask", "ai_filter": False}
    assert trader.journal(1)[0]["source"] == "claude"
    with pytest.raises(ValueError, match="not active"):
        dashboard.set_trade_settings("donchian-breakout", "ETHUSDT", None, "ask", source="claude")


def test_cli_auto_requires_confirmation(capsys):
    from strat import cli, trader
    state.write_json(trader.CONNECTIONS, {"demo": {"kind": "fake", "exchange": "binanceusdm", "testnet": True}})
    dashboard.activate("donchian-breakout", "BTCUSDT")
    with pytest.raises(SystemExit):
        cli.main(["trade", "donchian-breakout", "--symbol", "BTCUSDT", "--mode", "auto"])
    assert "--confirm-auto" in capsys.readouterr().out
    cli.main(["trade", "donchian-breakout", "--symbol", "BTCUSDT", "--mode", "auto", "--confirm-auto"])
    assert dashboard.load_active()[0]["trade"]["mode"] == "auto"
