"""`strat` command line. Every command prints JSON so agents can parse it."""
import argparse
import json
import sys
from typing import List, Optional

from . import backtest, dashboard, data, spec, state, trader


def _print(obj) -> None:
    json.dump(obj, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


def _candles(args, strat: spec.Strategy, cfg, bars: int) -> List[dict]:
    return data.load(args.data or cfg["data"]["source"], args.symbol, strat.timeframe, bars)


def _params(pairs: Optional[List[str]]) -> dict:
    out = {}
    for p in pairs or []:
        k, _, v = p.partition("=")
        try:
            out[k] = json.loads(v)
        except json.JSONDecodeError:
            out[k] = v
    return out


def cmd_init(args) -> None:
    path = state.init_config(force=args.force)
    _print({"config": str(path), "home": str(state.home())})


def cmd_list(args) -> None:
    rows = []
    for name, folder in spec.discover().items():
        try:
            s = spec.load_strategy(folder)
            bt = folder / "backtest.json"
            summary = json.loads(bt.read_text())["all"] if bt.exists() else None
            rows.append({"name": s.name, "mode": s.mode, "timeframe": s.timeframe, "markets": s.markets,
                         "tags": s.tags, "description": s.description,
                         "backtest": {k: summary[k] for k in ("return_pct", "max_drawdown_pct", "trades", "sharpe")}
                         if summary else None})
        except spec.SpecError as e:
            rows.append({"name": name, "error": str(e)})
    _print(rows)


def cmd_show(args) -> None:
    s = spec.get(args.name)
    _print({"name": s.name, "version": s.version, "author": s.author, "license": s.license, "mode": s.mode,
            "markets": s.markets, "timeframe": s.timeframe, "lookback": s.lookback, "params": s.params,
            "risk": s.risk, "tags": s.tags, "path": str(s.path),
            "skill": str(s.skill_path) if s.skill_path else None, "description": s.description})


def cmd_validate(args) -> None:
    found = spec.discover()
    names = args.names or list(found)
    report, ok = [], True
    for n in names:
        try:
            s = spec.load_strategy(found[n]) if n in found else spec.get(n)
            # smoke test: generate() must run on synthetic candles without error
            candles = [{"ts": i * 3_600_000, "open": 100 + i % 7, "high": 102 + i % 7, "low": 98 + i % 7,
                        "close": 100 + (i * 13) % 9, "volume": 1.0} for i in range(max(s.lookback, 60))]
            for pos in ("flat", "long", "short"):
                s.generate(candles, pos)
            report.append({"name": n, "ok": True})
        except Exception as e:  # noqa: BLE001 - report every failure
            ok = False
            report.append({"name": n, "ok": False, "error": str(e)})
    _print(report)
    if not ok:
        sys.exit(1)


def cmd_backtest(args) -> None:
    s = spec.get(args.name)
    cfg = state.load_config()
    symbol = args.symbol or s.markets[0]
    source = args.data or cfg["data"]["source"]
    candles = data.load(source, symbol, s.timeframe, args.bars)
    res = backtest.run(s, candles, params=_params(args.param), fee_bps=args.fee_bps,
                       slippage_bps=args.slippage_bps)
    res["symbol"] = symbol
    res["data_source"] = source
    if args.write:
        (s.path / "backtest.json").write_text(
            json.dumps({k: v for k, v in res.items() if k not in ("trades", "equity_curve")}, indent=2) + "\n")
    res.pop("equity_curve")
    if not args.trades:
        res.pop("trades")
    _print(res)


def cmd_signal(args) -> None:
    s = spec.get(args.name)
    candles = _candles(args, s, state.load_config(), s.lookback)
    sig = s.generate(candles[-s.lookback:], args.position, _params(args.param))
    _print({"strategy": s.name, "symbol": args.symbol.upper(), "bar_ts": candles[-1]["ts"],
            "close": candles[-1]["close"], **sig})


def cmd_trading(args) -> None:
    """Read-only trading status. Connecting exchanges and entering keys happens ONLY in the dashboard."""
    _print(trader.Trader(state.load_config()).summary())


def cmd_trade(args) -> None:
    """Set how an ACTIVE strategy trades. Keys and connections are dashboard-only."""
    if args.mode == "auto" and not args.confirm_auto:
        conns = trader.Trader(state.load_config()).connections()
        c = conns.get(args.connection) if args.connection else (next(iter(conns.values())) if len(conns) == 1 else {})
        where = f"{(c or {}).get('exchange')} ({'TESTNET / demo money' if (c or {}).get('testnet') else 'REAL MONEY'})" \
            if c else "the chosen connection"
        _print({"error": f"Auto places orders on {where} without asking. Confirm with the user in the chat, "
                         f"then re-run with --confirm-auto."})
        sys.exit(2)
    ai = None if args.ai_filter is None else args.ai_filter == "on"
    _print(dashboard.set_trade_settings(args.name, args.symbol, args.connection, args.mode, source="claude", ai=ai))


def cmd_ai_review(args) -> None:
    """Dry run: ask the AI filter about a hypothetical entry right now. Places no order."""
    from . import ai_filter, indicators, signals
    s = spec.get(args.name)
    cfg = state.load_config()
    candles = data.load("binance", args.symbol, s.timeframe, 300)
    last = candles[-1]
    atr = indicators.atr(candles, 14)[-1] or last["close"] * 0.01
    d = 1 if args.side == "long" else -1
    sig = signals.make(s.name, s.version, args.symbol.upper(), data.timeframe_ms(s.timeframe), s.timeframe,
                       last["ts"], args.side, last["close"], last["close"] - d * 1.5 * atr,
                       last["close"] + d * 2.25 * atr, "dry run requested by the user (hypothetical entry)")
    ctx = {**trader.Trader(cfg)._ctx(), "limits": cfg["limits"]}
    _print({"signal": sig, "verdict": ai_filter.review(sig, s, candles, ctx, cfg)})


def cmd_kill(args) -> None:
    _print(trader.Trader(state.load_config()).kill(True))


def cmd_unkill(args) -> None:
    _print(trader.Trader(state.load_config()).kill(False))


def cmd_scan(args) -> None:
    res = dashboard.scan_active(state.load_config())
    if not res["rows"] and not res["errors"]:
        _print({"active": [], "hint": "Nothing is active. Use `strat activate <strategy> --symbol <SYMBOL>`.",
                "library": [name for name in spec.discover()]})
        return
    _print({"errors": res["errors"],
            "active": [{k: r.get(k) for k in ("strategy", "symbol", "timeframe", "state", "price", "signal",
                                              "open_trade")} for r in res["rows"]],
            "recent_signals": res["signal_log"][:10]})


def cmd_activate(args) -> None:
    _print(dashboard.activate(args.name, args.symbol))


def cmd_deactivate(args) -> None:
    _print(dashboard.deactivate(args.name, args.symbol))


def cmd_active(args) -> None:
    _print(dashboard.load_active())


def cmd_dashboard(args) -> None:
    state.init_config()
    dashboard.serve(state.load_config(), args.host, args.port, args.open)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="strat", description="Run portable trading strategies from any coding agent.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_)
        sp.set_defaults(fn=fn)
        return sp

    sp = add("init", cmd_init, "create ~/.stratbook/config.yaml with default hard limits")
    sp.add_argument("--force", action="store_true")
    add("list", cmd_list, "list strategies")
    sp = add("show", cmd_show, "show one strategy")
    sp.add_argument("name")
    sp = add("validate", cmd_validate, "validate strategy folders")
    sp.add_argument("names", nargs="*")

    sp = add("backtest", cmd_backtest, "backtest a strategy")
    sp.add_argument("name")
    sp.add_argument("--symbol")
    sp.add_argument("--bars", type=int, default=3000)
    sp.add_argument("--data", help="binance | csv:<path> | - (JSON on stdin)")
    sp.add_argument("--param", action="append", help="override a param, e.g. --param fast=12")
    sp.add_argument("--fee-bps", type=float, default=0.0)
    sp.add_argument("--slippage-bps", type=float, default=0.0)
    sp.add_argument("--write", action="store_true", help="write backtest.json into the strategy folder")
    sp.add_argument("--trades", action="store_true", help="include the trade list")

    sp = add("signal", cmd_signal, "compute the current signal (no orders)")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    sp.add_argument("--data", help="binance | csv:<path> | - (JSON on stdin)")
    sp.add_argument("--position", default="flat", choices=["flat", "long", "short"])
    sp.add_argument("--param", action="append")

    sp = add("trade", cmd_trade, "set trading for an active strategy: off | ask | auto (keys only in the dashboard)")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    sp.add_argument("--mode", required=True, choices=["off", "ask", "auto"])
    sp.add_argument("--connection", help="connection name (defaults to the current or only one)")
    sp.add_argument("--confirm-auto", action="store_true", help="required for auto, after the user confirmed")
    sp.add_argument("--ai-filter", choices=["on", "off"], help="Claude reviews each entry before it is traded")

    sp = add("ai-review", cmd_ai_review, "dry run: ask the AI filter about a hypothetical entry now (no order)")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    sp.add_argument("--side", default="long", choices=["long", "short"])

    add("trading", cmd_trading, "trading status: connections (no keys), positions, approvals, journal")
    add("kill", cmd_kill, "kill switch ON: skip pending approvals, close every position stratbook opened")
    add("unkill", cmd_unkill, "kill switch OFF")

    sp = add("activate", cmd_activate, "start watching a strategy on a market (live)")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    sp = add("deactivate", cmd_deactivate, "stop watching a strategy on a market")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    add("active", cmd_active, "list active strategy x market pairs")
    add("scan", cmd_scan, "evaluate every active pair once and print signals")
    sp = add("dashboard", cmd_dashboard, "open the live dashboard (active strategies, signals, history)")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--open", action="store_true", help="open the browser")
    return p


def main(argv: Optional[List[str]] = None) -> None:
    args = build_parser().parse_args(argv)
    try:
        args.fn(args)
    except (spec.SpecError, ValueError, RuntimeError, OSError) as e:
        _print({"error": str(e)})
        sys.exit(2)


if __name__ == "__main__":
    main()
