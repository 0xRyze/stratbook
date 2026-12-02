"""The stratbook signal standard (``stratbook.signal/v1``).

Every strategy's decision is published in this one format, whatever reads it (dashboard,
history file, trader, webhooks)::

    {"spec": "stratbook.signal/v1", "id": "fast-ema-1m:BTCUSDT:1796211960000:enter_long",
     "strategy": "fast-ema-1m", "strategy_version": "0.1.0", "symbol": "BTCUSDT", "timeframe": "1m",
     "bar_ts": 1796211960000, "action": "enter_long" | "enter_short" | "exit",
     "ref_price": 60046.39, "stop": 59950.1, "target": 60190.5, "reason": "...",
     "created_at": 1796212020, "expires_at": 1796212080}

``id`` is unique per strategy, market, candle and action, so a consumer never acts twice.
``expires_at`` is the close of the next candle: a signal older than that must not be traded.
There is deliberately no quantity: sizing depends on each user's account.
"""
import time
from typing import Dict, Optional

SPEC = "stratbook.signal/v1"
ACTIONS = {"long": "enter_long", "short": "enter_short", "flat": "exit"}


def make(strategy: str, version: str, symbol: str, timeframe_ms: int, timeframe: str, bar_ts: int, action: str,
         ref_price: float, stop: Optional[float], target: Optional[float], reason: str) -> Dict:
    act = ACTIONS.get(action, action)
    if act not in ACTIONS.values():
        raise ValueError(f"not a tradable action: {action!r}")
    now = int(time.time())
    return {
        "spec": SPEC, "id": f"{strategy}:{symbol}:{bar_ts}:{act}",
        "strategy": strategy, "strategy_version": version, "symbol": symbol, "timeframe": timeframe,
        "bar_ts": bar_ts, "action": act, "ref_price": ref_price,
        "stop": stop if act != "exit" else None, "target": target if act != "exit" else None,
        "reason": reason, "created_at": now,
        "expires_at": (bar_ts + 2 * timeframe_ms) // 1000,  # close of the candle after the signal
    }


def side(signal: Dict) -> Optional[str]:
    return {"enter_long": "long", "enter_short": "short"}.get(signal["action"])
