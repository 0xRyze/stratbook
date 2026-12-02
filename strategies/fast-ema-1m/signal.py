"""Fast EMA crossover on 1-minute candles. Built to fire often so the live dashboard can be tested."""
from strat.indicators import atr, closes, crossed_above, crossed_below, ema


def generate(candles, params, position):
    c = closes(candles)
    fast, slow = ema(c, params["fast"]), ema(c, params["slow"])
    a = atr(candles, params["atr_period"])[-1]
    if a is None or slow[-1] is None:
        return {"action": "hold", "reason": "warming up"}
    price = c[-1]
    risk = a * params["atr_stop"]
    if crossed_above(fast, slow):
        return {"action": "long", "stop": price - risk, "target": price + risk * params["reward_risk"],
                "reason": f"EMA{params['fast']} crossed above EMA{params['slow']}"}
    if crossed_below(fast, slow):
        return {"action": "short", "stop": price + risk, "target": price - risk * params["reward_risk"],
                "reason": f"EMA{params['fast']} crossed below EMA{params['slow']}"}
    return {"action": "hold", "reason": "no cross"}
