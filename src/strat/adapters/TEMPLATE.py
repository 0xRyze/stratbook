"""Template for a LOCAL adapter: connect stratbook to a broker CCXT does not cover.

1. Copy this file to ~/.stratbook/adapters/<name>.py  (it stays on your machine).
2. Fill in the methods using your broker's official API or SDK.
3. In the dashboard: Connect exchange -> Local adapter -> <name>.
Your keys are stored in the OS keychain and passed to __init__ as ``secret``.
"""
from strat.adapters import BaseAdapter, ProtectionError  # noqa: F401


class Adapter(BaseAdapter):
    label = "My broker"

    def check(self):
        # e.g. call the broker's account endpoint with self.secret["api_key"]
        return {"ok": True, "balance": 0.0, "currency": "USD"}

    def balance(self, symbol):
        raise NotImplementedError

    def price(self, symbol):
        raise NotImplementedError

    def position(self, symbol):
        raise NotImplementedError  # return None or {"side","qty","entry","liquidation","unrealized_pnl"}

    def round_qty(self, symbol, qty):
        raise NotImplementedError

    def free_margin(self, symbol):
        raise NotImplementedError  # margin still available for new positions

    def exit_fills(self, symbol, side, since_ms):
        return None  # optional: {"price", "qty", "fee"} of the fills that closed the position

    def open(self, symbol, side, qty, stop, target, leverage, margin_mode, max_slippage_pct=0.2):
        # 1. entry that fills only within max_slippage_pct of the current price (else NoFillError)
        # 2. stop-loss order AT THE BROKER (reduce-only) for the filled qty  3. optional target
        # If the stop fails: close the position, then raise ProtectionError(...)
        raise NotImplementedError

    def cleanup(self, symbol):
        # cancel ALL open orders for symbol, including stop/target (conditional) orders; return count
        raise NotImplementedError

    def close(self, symbol):
        raise NotImplementedError
