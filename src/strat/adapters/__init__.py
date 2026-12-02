"""The adapter standard: how stratbook talks to any exchange or broker.

stratbook ships ONE adapter, a thin wrapper over CCXT (``ccxt_connector``), which covers
the futures markets of ~60 crypto exchanges. For anything else, write a local adapter:
drop ``~/.stratbook/adapters/<name>.py`` defining ``class Adapter(BaseAdapter)``. See
``adapters/TEMPLATE.py`` in the repo.

Symbols are stratbook symbols such as ``BTCUSDT``. Quantities are in the base asset
(BTC), never in exchange contracts; the adapter converts.
"""
import importlib.util
from typing import Dict, List, Optional

from .. import state


class AdapterError(RuntimeError):
    pass


class NoFillError(AdapterError):
    """Nothing filled within the allowed slippage: no position was opened."""


class ProtectionError(AdapterError):
    """The stop-loss could not be placed; the adapter has already closed the position."""


class BaseAdapter:
    #: shown in the dashboard
    label = "adapter"

    def __init__(self, connection: Dict, secret: Dict[str, str]):
        self.connection = connection
        self.secret = secret

    # ---- account
    def check(self) -> Dict:
        """Verify the keys work. Return {"ok": True, "balance": float, "currency": "USDT", ...}."""
        raise NotImplementedError

    def balance(self, symbol: str) -> float:
        """Account equity (total) for ``symbol``'s quote currency. Used for risk per trade."""
        raise NotImplementedError

    def free_margin(self, symbol: str) -> float:
        """Margin still free for new positions. Caps position size. Defaults to balance()."""
        return self.balance(symbol)

    def exit_fills(self, symbol: str, side: str, since_ms: int) -> Optional[Dict]:
        """Actual fills that closed a ``side`` position since ``since_ms``:
        {"price": average, "qty": total, "fee": total fees in quote} or None if unknown."""
        return None

    def price(self, symbol: str) -> float:
        raise NotImplementedError

    # ---- positions
    def position(self, symbol: str) -> Optional[Dict]:
        """Open position or None: {"side", "qty", "entry", "liquidation", "unrealized_pnl"}."""
        raise NotImplementedError

    def round_qty(self, symbol: str, qty: float) -> float:
        """Round down to what the market accepts; 0.0 if below the minimum order size."""
        raise NotImplementedError

    def open(self, symbol: str, side: str, qty: float, stop: float, target: Optional[float],
             leverage: float, margin_mode: str, max_slippage_pct: float = 0.2) -> Dict:
        """Entry that fills only within ``max_slippage_pct`` of the current price (raise NoFillError
        if nothing fills), plus reduce-only stop (and target) ON THE EXCHANGE for the filled qty.

        Returns {"order_id", "price", "qty", "stop_order_id", "target_order_id", "warnings": [...]}.
        If the stop cannot be placed the adapter must close the position and raise ProtectionError.
        """
        raise NotImplementedError

    def cleanup(self, symbol: str) -> int:
        """Cancel EVERY open order for ``symbol`` (normal and conditional/stop orders) and
        return how many were cancelled. Called after a position closes for any reason, so no
        stop or target is ever left behind to hit a future position."""
        raise NotImplementedError

    def close(self, symbol: str) -> Dict:
        """Cancel this symbol's open orders and close the position at market.
        Returns {"order_id", "price", "qty"} or {} if there was nothing to close."""
        raise NotImplementedError


def local_adapters() -> List[str]:
    d = state.home() / "adapters"
    return sorted(p.stem for p in d.glob("*.py")) if d.exists() else []


def build(connection: Dict, secret: Dict[str, str]) -> BaseAdapter:
    kind = connection.get("kind", "ccxt")
    if kind == "ccxt":
        from .ccxt_connector import CCXTAdapter
        return CCXTAdapter(connection, secret)
    if kind == "local":
        path = state.home() / "adapters" / f"{connection['adapter']}.py"
        if not path.exists():
            raise AdapterError(f"local adapter {path} not found")
        spec = importlib.util.spec_from_file_location(f"stratbook_local_{connection['adapter']}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cls = getattr(mod, "Adapter", None)
        if not (isinstance(cls, type) and issubclass(cls, BaseAdapter)):
            raise AdapterError(f"{path} must define class Adapter(BaseAdapter)")
        return cls(connection, secret)
    if kind == "fake":  # used by the tests only
        from .fake import FakeAdapter
        return FakeAdapter(connection, secret)
    raise AdapterError(f"unknown adapter kind {kind!r}")
