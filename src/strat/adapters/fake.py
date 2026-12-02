"""An in-memory exchange used by the tests (and handy for trying the flow without keys)."""
from typing import Dict, Optional

from . import BaseAdapter, ProtectionError

BOOK: Dict[str, Dict] = {}  # shared across instances: {"prices": {}, "positions": {}, "orders": [], "balance": x}


def reset(balance: float = 10_000.0, prices: Optional[Dict[str, float]] = None, fail_stop: bool = False) -> Dict:
    BOOK.clear()
    BOOK.update({"balance": balance, "prices": dict(prices or {}), "positions": {}, "orders": [],
                 "fail_stop": fail_stop, "fill_slippage_pct": 0.0, "exit_fills": {}})
    return BOOK


def _live_price(symbol: str) -> float:
    import json
    import urllib.request
    url = f"https://data-api.binance.vision/api/v3/ticker/price?symbol={symbol}"
    with urllib.request.urlopen(url, timeout=10) as r:
        return float(json.loads(r.read())["price"])


class FakeAdapter(BaseAdapter):
    """Pretend exchange: fills at the live Binance price when no test price is set."""
    label = "fake exchange"

    def __init__(self, connection, secret):
        super().__init__(connection, secret)
        if not BOOK:
            reset()

    def check(self):
        return {"ok": True, "balance": BOOK["balance"], "currency": "USDT"}

    def balance(self, symbol):
        return BOOK["balance"]

    def free_margin(self, symbol):
        used = sum(p["qty"] * p["entry"] for p in BOOK["positions"].values())
        return BOOK["balance"] - used

    def exit_fills(self, symbol, side, since_ms):
        return BOOK["exit_fills"].get(symbol)

    def price(self, symbol):
        return BOOK["prices"].get(symbol) or _live_price(symbol)

    def position(self, symbol):
        return BOOK["positions"].get(symbol)

    def round_qty(self, symbol, qty):
        q = int(qty * 1000) / 1000
        return q if q >= 0.001 else 0.0

    def open(self, symbol, side, qty, stop, target, leverage, margin_mode, max_slippage_pct=0.2):
        from . import NoFillError
        if BOOK.get("fill_slippage_pct", 0) > max_slippage_pct:
            raise NoFillError("nothing filled within the allowed slippage")
        if qty * self.price(symbol) > self.free_margin(symbol) * leverage + 1e-6:
            from . import AdapterError
            raise AdapterError('{"code":-2019,"msg":"Margin is insufficient."}')
        p = self.price(symbol)
        BOOK["positions"][symbol] = {"side": side, "qty": qty, "entry": p, "liquidation": None, "unrealized_pnl": 0.0}
        BOOK["orders"].append(("open", symbol, side, qty))
        if BOOK.get("fail_stop"):
            self.close(symbol)
            raise ProtectionError("exchange rejected the stop order; position closed")
        BOOK["orders"].append(("stop", symbol, stop))
        return {"order_id": f"o{len(BOOK['orders'])}", "price": p, "qty": qty, "stop_order_id": "s1",
                "target_order_id": "t1" if target else None, "warnings": []}

    def cleanup(self, symbol):
        before = len(BOOK["orders"])
        BOOK["orders"] = [o for o in BOOK["orders"] if not (o[0] in ("stop", "target") and o[1] == symbol)]
        BOOK.setdefault("cleanups", []).append(symbol)
        return before - len(BOOK["orders"])

    def close(self, symbol):
        self.cleanup(symbol)
        pos = BOOK["positions"].pop(symbol, None)
        if not pos:
            return {}
        BOOK["orders"].append(("close", symbol, pos["qty"]))
        return {"order_id": f"c{len(BOOK['orders'])}", "price": self.price(symbol), "qty": pos["qty"]}
