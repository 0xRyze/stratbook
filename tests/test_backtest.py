from strat import backtest


def test_no_lookahead(strategy_factory, candles):
    """generate() must never see a bar beyond the one it is deciding on."""
    s = strategy_factory(body="SEEN.append(candles[-1]['ts']); return {'action': 'hold'}", extra="SEEN = []")
    s.generate(candles[:60])  # load the module
    seen = s._generate.__globals__["SEEN"]
    seen.clear()
    backtest.run(s, candles)
    ts = [c["ts"] for c in candles]
    # each call's newest bar is strictly increasing and never the final bar (nothing left to fill on)
    assert seen == sorted(set(seen))
    assert seen[-1] == ts[-2]


def test_stop_loss_costs_one_r_without_fees(strategy_factory, candles):
    body = ("p = candles[-1]['close']\n    "
            "return {'action': 'long', 'stop': p - 0.01, 'target': None} if position == 'flat' else {'action': 'hold'}")
    s = strategy_factory(body=body)
    res = backtest.run(s, candles, fee_bps=0, slippage_bps=0)
    stops = [t for t in res["trades"] if t["exit_reason"] in ("stop", "stop_gap")]
    assert stops, "expected stop-outs with a 0.01 stop"
    assert all(t["r"] <= -0.999 for t in stops if t["exit_reason"] == "stop")


def test_costs_reduce_pnl(strategy_factory, candles):
    body = ("p = candles[-1]['close']\n    "
            "return {'action': 'long' if (candles[-1]['ts'] // 3600000) % 2 else 'flat', 'stop': p * 0.9}")
    s = strategy_factory(body=body)
    free = backtest.run(s, candles, fee_bps=0, slippage_bps=0)["all"]["net_pnl"]
    costly = backtest.run(s, candles, fee_bps=10, slippage_bps=5)["all"]["net_pnl"]
    assert costly < free


def test_short_disabled(strategy_factory, candles):
    s = strategy_factory(body="p = candles[-1]['close']\n    return {'action': 'short', 'stop': p * 1.1}",
                         risk={"risk_per_trade_pct": 1.0, "max_leverage": 1.0, "allow_short": False})
    assert backtest.run(s, candles)["all"]["trades"] == 0
