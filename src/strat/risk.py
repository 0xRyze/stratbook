"""Hard risk limits, checked in code before any order reaches an exchange.

``check`` returns a list of human-readable violations (empty = allowed).
Closing a position is never blocked.
"""
import time
from typing import Dict, List


def check(order: Dict, ctx: Dict, cfg: Dict) -> List[str]:
    """order: {"symbol","side","qty","price","stop","risk_usd"}
    ctx: {"kill": bool, "open_positions": int, "pnl_today": float, "orders_last_hour": int}"""
    lim = cfg["limits"]
    v: List[str] = []
    if ctx.get("kill"):
        v.append("the kill switch is on")
    allowed = [s.upper() for s in lim.get("allowed_symbols") or []]
    if allowed and order["symbol"].upper() not in allowed:
        v.append(f"{order['symbol']} is not in your allowed symbols")
    d = 1 if order["side"] == "long" else -1
    if order.get("stop") is None:
        v.append("the signal has no stop-loss")
    elif (order["stop"] - order["price"]) * d >= 0:
        v.append(f"the stop {order['stop']} is on the wrong side of the price {order['price']}")
    if order["qty"] <= 0:
        v.append("the order is below the exchange's minimum size for your risk settings")
    notional = order["qty"] * order["price"]
    if notional > lim["max_notional_usd"] * 1.0001:
        v.append(f"position size ${notional:,.0f} is above your max ${lim['max_notional_usd']:,.0f}")
    if order.get("risk_usd", 0) > lim["max_risk_per_trade_usd"] * 1.0001:
        v.append(f"risk ${order['risk_usd']:,.2f} is above your max ${lim['max_risk_per_trade_usd']:,.2f} per trade")
    if ctx.get("open_positions", 0) >= lim["max_open_positions"]:
        v.append(f"{ctx['open_positions']} positions are already open (your max is {lim['max_open_positions']})")
    if ctx.get("pnl_today", 0.0) <= -abs(lim["max_daily_loss_usd"]):
        v.append(f"today's loss ${-ctx['pnl_today']:,.2f} reached your daily max ${lim['max_daily_loss_usd']:,.2f}")
    if ctx.get("orders_last_hour", 0) >= lim["max_orders_per_hour"]:
        v.append(f"you reached your max of {lim['max_orders_per_hour']} orders per hour")
    return v


def utc_day_start(now: float = None) -> int:
    now = int(now or time.time())
    return now - now % 86_400
