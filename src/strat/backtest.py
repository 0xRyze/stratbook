"""Bar-by-bar backtester for the strategy spec.

Rules (kept simple and conservative so results are comparable across strategies):

* ``generate`` sees only closed bars up to bar ``i``; its action fills at the OPEN of bar
  ``i + 1`` (no look-ahead).
* Stops and targets are checked against each bar's high/low. If both are touched in the
  same bar the STOP is assumed to fill first. A gap through the stop fills at the open.
* Entries are sized so that hitting the stop loses ``risk_per_trade_pct`` of equity, capped
  at ``max_leverage`` x equity in notional.
* Fees and slippage are off by default (``fee_bps`` / ``slippage_bps`` = 0); set them to
  charge every fill.
* The last ``oos_fraction`` of bars is reported separately as out-of-sample.
"""
import math
from typing import Dict, List, Optional

from .data import timeframe_ms
from .spec import Strategy

YEAR_MS = 365 * 86_400_000


def run(
    strategy: Strategy,
    candles: List[dict],
    params: Optional[dict] = None,
    starting_equity: float = 10_000.0,
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
    oos_fraction: float = 0.3,
) -> Dict:
    if len(candles) < 50:
        raise ValueError(f"need at least 50 candles, got {len(candles)}")
    risk = strategy.risk
    fee = fee_bps / 10_000
    slip = slippage_bps / 10_000
    equity = starting_equity
    pos: Optional[dict] = None
    pending: Optional[dict] = None
    trades: List[dict] = []
    curve: List[float] = []
    skipped = 0
    split_ts = candles[int(len(candles) * (1 - oos_fraction))]["ts"]

    def close(price: float, ts: int, why: str) -> None:
        nonlocal equity, pos
        d = 1 if pos["side"] == "long" else -1
        fill = price * (1 - d * slip)
        exit_pnl = (fill - pos["entry"]) * pos["qty"] * d - fill * pos["qty"] * fee
        equity += exit_pnl  # the entry fee was already taken from equity at entry
        pnl = exit_pnl - pos["entry_fee"]
        trades.append(
            {
                "side": pos["side"],
                "entry_ts": pos["ts"],
                "exit_ts": ts,
                "entry": round(pos["entry"], 8),
                "exit": round(fill, 8),
                "qty": pos["qty"],
                "pnl": pnl,
                "r": pnl / pos["risk_usd"] if pos["risk_usd"] else 0.0,
                "exit_reason": why,
            }
        )
        pos = None

    def open_(side: str, price: float, ts: int, stop: Optional[float], target: Optional[float]) -> bool:
        nonlocal equity, pos
        d = 1 if side == "long" else -1
        fill = price * (1 + d * slip)
        if stop is None or (stop - fill) * d >= 0:
            return False  # no stop, or the open already gapped through it
        risk_usd = equity * risk["risk_per_trade_pct"] / 100
        qty = risk_usd / abs(fill - stop)
        qty = min(qty, equity * risk["max_leverage"] / fill)
        if qty <= 0:
            return False
        entry_fee = fill * qty * fee
        equity -= entry_fee
        pos = {
            "side": side,
            "qty": qty,
            "entry": fill,
            "stop": stop,
            "target": target,
            "ts": ts,
            "risk_usd": abs(fill - stop) * qty,
            "entry_fee": entry_fee,
        }
        return True

    for i, bar in enumerate(candles):
        # 1. act on the previous bar's signal at this bar's open
        if pending is not None:
            action = pending["action"]
            if action == "short" and not risk["allow_short"]:
                action = "flat"
            if pos and (action == "flat" or action != pos["side"]):
                close(bar["open"], bar["ts"], "signal")
            if action in ("long", "short"):
                if pos is None:
                    if not open_(action, bar["open"], bar["ts"], pending["stop"], pending["target"]):
                        skipped += 1
                elif pending["stop"] is not None:
                    pos["stop"], pos["target"] = pending["stop"], pending["target"]
            pending = None

        # 2. stops and targets inside this bar
        if pos:
            d = 1 if pos["side"] == "long" else -1
            stop, target = pos["stop"], pos["target"]
            if (bar["open"] - stop) * d <= 0:
                close(bar["open"], bar["ts"], "stop_gap")
            elif (bar["low"] if d == 1 else bar["high"]) * d <= stop * d:
                close(stop, bar["ts"], "stop")
            elif target is not None and (bar["high"] if d == 1 else bar["low"]) * d >= target * d:
                close(target, bar["ts"], "target")

        # 3. mark to market
        unreal = 0.0
        if pos:
            d = 1 if pos["side"] == "long" else -1
            unreal = (bar["close"] - pos["entry"]) * pos["qty"] * d
        curve.append(equity + unreal)

        # 4. new signal at this bar's close
        if i < len(candles) - 1 and i + 1 >= min(strategy.lookback, 50):
            window = candles[max(0, i + 1 - strategy.lookback) : i + 1]
            sig = strategy.generate(window, pos["side"] if pos else "flat", params)
            if sig["action"] != "hold":
                pending = sig

    if pos:
        close(candles[-1]["close"], candles[-1]["ts"], "end")
        curve[-1] = equity

    bars_per_year = YEAR_MS / timeframe_ms(strategy.timeframe)
    return {
        "strategy": strategy.name,
        "version": strategy.version,
        "params": {**strategy.params, **(params or {})},
        "timeframe": strategy.timeframe,
        "bars": len(candles),
        "from_ts": candles[0]["ts"],
        "to_ts": candles[-1]["ts"],
        "costs": {"fee_bps": fee_bps, "slippage_bps": slippage_bps},
        "skipped_entries": skipped,
        "all": _metrics(trades, curve, starting_equity, bars_per_year),
        "out_of_sample": {
            "from_ts": split_ts,
            **_trade_metrics([t for t in trades if t["entry_ts"] >= split_ts], starting_equity),
        },
        "trades": trades,
        "equity_curve": _downsample([[c["ts"], round(v, 2)] for c, v in zip(candles, curve)], 240),
    }


def _downsample(points: List[list], n: int) -> List[list]:
    if len(points) <= n:
        return points
    step = len(points) / n
    out = [points[int(i * step)] for i in range(n)]
    out[-1] = points[-1]
    return out


def _trade_metrics(trades: List[dict], start: float) -> Dict:
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [t["pnl"] for t in trades if t["pnl"] <= 0]
    gross_loss = -sum(losses)
    net = sum(t["pnl"] for t in trades)
    return {
        "trades": len(trades),
        "win_rate": round(len(wins) / len(trades), 4) if trades else 0.0,
        "net_pnl": round(net, 2),
        "return_pct": round(net / start * 100, 2),
        "profit_factor": round(sum(wins) / gross_loss, 3) if gross_loss > 0 else None,
        "avg_r": round(sum(t["r"] for t in trades) / len(trades), 3) if trades else 0.0,
    }


def _metrics(trades: List[dict], curve: List[float], start: float, bars_per_year: float) -> Dict:
    peak, max_dd = curve[0], 0.0
    for v in curve:
        peak = max(peak, v)
        max_dd = max(max_dd, (peak - v) / peak)
    rets = [(b - a) / a for a, b in zip(curve, curve[1:]) if a]
    sharpe = None
    if len(rets) > 1:
        mean = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / (len(rets) - 1))
        if sd > 0:
            sharpe = round(mean / sd * math.sqrt(bars_per_year), 3)
    out = _trade_metrics(trades, start)
    out.update(
        {
            "final_equity": round(curve[-1], 2),
            "max_drawdown_pct": round(max_dd * 100, 2),
            "sharpe": sharpe,
        }
    )
    return out
