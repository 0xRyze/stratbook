"""Donchian channel breakout with a trailing exit channel."""
from strat.indicators import atr, closes, highs, lows


def generate(candles, params, position):
    n_in, n_out = params["entry_period"], params["exit_period"]
    if len(candles) < n_in + 2:
        return {"action": "hold", "reason": "warming up"}
    c, h, l = closes(candles), highs(candles), lows(candles)
    a = atr(candles, params["atr_period"])[-1]
    price = c[-1]
    # channels from the bars BEFORE the current one, so the current close can break them
    upper, lower = max(h[-n_in - 1:-1]), min(l[-n_in - 1:-1])
    exit_low, exit_high = min(l[-n_out - 1:-1]), max(h[-n_out - 1:-1])

    if position == "long" and price < exit_low:
        return {"action": "flat", "reason": f"close below {n_out}-bar low"}
    if position == "short" and price > exit_high:
        return {"action": "flat", "reason": f"close above {n_out}-bar high"}
    if a is None:
        return {"action": "hold", "reason": "warming up"}
    if position != "long" and price > upper:
        return {"action": "long", "stop": price - a * params["atr_stop"], "target": None,
                "reason": f"close {price:.2f} broke the {n_in}-bar high {upper:.2f}"}
    if position != "short" and price < lower:
        return {"action": "short", "stop": price + a * params["atr_stop"], "target": None,
                "reason": f"close {price:.2f} broke the {n_in}-bar low {lower:.2f}"}
    return {"action": "hold", "reason": "inside the channel"}
