"""Live dashboard: the user's ACTIVE strategies, watched in real time.

* Library  - every strategy in the repo. Backtests are computed only when opened.
* Active   - strategy x market pairs the user switched on (``~/.stratbook/active.json``).
             Only these are watched, over one Binance WebSocket connection.

On every candle update the page gets the live price; when a candle CLOSES the strategy's
signal is computed immediately and new signals are logged and pushed to the page.

    strat dashboard [--open]          # http://127.0.0.1:8765
    strat activate donchian-breakout --symbol BTCUSDT
"""
import json
import queue
import secrets as pysecrets
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import ai_filter, backtest, data, signals, spec, state, trader
from .wsclient import WebSocket

HTML = Path(__file__).with_name("dashboard.html")
SIGNALS = "signals.jsonl"
BACKTEST_FIELDS = ("metrics", "out_of_sample", "equity_curve", "trades", "bars", "from_ts", "to_ts")
ACTIVE = "active.json"
BARS = 1500
WS_BASE = "wss://data-stream.binance.vision/stream?streams="
_fetch_lock = threading.Lock()


# ----------------------------------------------------------------- active set (shared with the CLI)

def load_active() -> List[Dict]:
    return state.read_json(ACTIVE, [])


def _save_active(items: List[Dict]) -> None:
    state.write_json(ACTIVE, items)


def activate(strategy: str, symbol: str) -> Dict:
    s = spec.get(strategy)  # validates the name
    symbol = symbol.upper()
    items = load_active()
    if not any(a["strategy"] == s.name and a["symbol"] == symbol for a in items):
        items.append({"strategy": s.name, "symbol": symbol, "activated_at": int(time.time())})
        _save_active(items)
    return {"ok": True, "active": items}


def deactivate(strategy: str, symbol: str) -> Dict:
    symbol = symbol.upper()
    items = [a for a in load_active() if not (a["strategy"] == strategy and a["symbol"] == symbol)]
    _save_active(items)
    return {"ok": True, "active": items}


def set_trade_settings(strategy: str, symbol: str, connection: Optional[str], mode: str, source: str,
                       ai: Optional[bool] = None) -> Dict:
    """Choose where and how an active strategy trades. Shared by the dashboard and `strat trade`.
    A running dashboard notices the change within ~2 seconds."""
    if mode not in trader.MODES:
        raise ValueError(f"mode must be one of: {', '.join(trader.MODES)}")
    conns = trader.Trader.__new__(trader.Trader).connections()
    items = load_active()
    entry = next((a for a in items if a["strategy"] == strategy and a["symbol"] == symbol.upper()), None)
    if entry is None:
        raise ValueError(f"{strategy} on {symbol.upper()} is not active. Activate it first.")
    if connection is None:  # keep the current one, or the only one there is
        connection = (entry.get("trade") or {}).get("connection") or (next(iter(conns)) if len(conns) == 1 else None)
    if mode != "off":
        if not conns:
            raise ValueError("no exchange is connected. Connect one in the dashboard (Trading tab) first.")
        if connection not in conns:
            raise ValueError(f"choose a connection: {', '.join(conns)}")
    if ai is None:
        ai = bool((entry.get("trade") or {}).get("ai_filter"))
    if ai and not ai_filter.available():
        raise ValueError("the AI filter needs Claude Code (the `claude` command) installed on this computer")
    entry["trade"] = {"connection": connection, "mode": mode, "ai_filter": ai}
    _save_active(items)
    conn = conns.get(connection) or {}
    trader._journal("trade_settings", strategy=strategy, symbol=symbol.upper(), connection=connection, mode=mode,
                    ai_filter=ai, source=source, testnet=conn.get("testnet"))
    return {"ok": True, "strategy": strategy, "symbol": symbol.upper(), "connection": connection, "mode": mode,
            "ai_filter": ai,
            "exchange": conn.get("exchange"), "real_money": (not conn.get("testnet")) if conn else None}


# ----------------------------------------------------------------- signal log

def _log_signal(entry: Dict) -> bool:
    """Append a signal once per (strategy, symbol, bar, action). True if it was new."""
    path = state.home() / SIGNALS
    key = (entry["strategy"], entry["symbol"], entry["bar_ts"], entry["action"])
    if path.exists():
        for line in path.read_text().splitlines()[-1000:]:
            e = json.loads(line)
            if (e["strategy"], e["symbol"], e["bar_ts"], e["action"]) == key:
                return False
    with open(path, "a") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    return True


def signal_log(limit: int = 200) -> List[Dict]:
    path = state.home() / SIGNALS
    if not path.exists():
        return []
    rows = [json.loads(l) for l in path.read_text().splitlines() if l.strip()]
    return rows[-limit:][::-1]


# ----------------------------------------------------------------- evaluation

def _library() -> List[Dict]:
    out = []
    for name, folder in spec.discover().items():
        try:
            s = spec.load_strategy(folder)
        except spec.SpecError:
            continue
        out.append({"strategy": s.name, "description": s.description, "mode": s.mode, "timeframe": s.timeframe,
                    "markets": s.markets, "tags": s.tags, "params": s.params, "risk": s.risk,
                    "author": s.author, "version": s.version})
    return out


_candle_cache: Dict[Tuple[str, str], Tuple[float, List[dict]]] = {}


def _load_candles(symbol: str, timeframe: str, max_age: float = 30.0) -> List[dict]:
    """Closed candles, re-fetched at most every ``max_age`` seconds (or when a new candle is due)."""
    key = (symbol.upper(), timeframe)
    with _fetch_lock:
        hit = _candle_cache.get(key)
        now = time.time()
        if hit and now - hit[0] < max_age:
            next_close_ms = hit[1][-1]["ts"] + 2 * data.timeframe_ms(timeframe)
            if now * 1000 < next_close_ms:
                return list(hit[1])
        candles = data.load("binance", symbol, timeframe, BARS)
        _candle_cache[key] = (now, candles)
        return list(candles)


def evaluate(s: spec.Strategy, symbol: str, candles: List[dict], cfg: Dict, log: bool = True) -> Tuple[Dict, Optional[Dict]]:
    """Backtest + current signal for one strategy x market. Returns (item, new_signal_or_None)."""
    ex = cfg["execution"]
    bt = backtest.run(s, candles, fee_bps=ex["fee_bps"], slippage_bps=ex["slippage_bps"])
    trades = bt["trades"]
    open_trade = trades[-1] if trades and trades[-1]["exit_reason"] == "end" else None
    position = open_trade["side"] if open_trade else "flat"
    last = candles[-1]
    sig = s.generate(candles[-s.lookback:], position)
    sig["bar_ts"] = last["ts"]
    if sig["action"] in ("long", "short") and sig["action"] != position:
        label = f"{sig['action'].upper()} signal"
    elif sig["action"] == "flat" and position != "flat":
        label = "EXIT signal"
    elif position != "flat":
        label = f"In {position.upper()}"
    else:
        label = "Waiting"
    fresh = label.endswith("signal")
    new_signal = None
    if fresh and log:
        entry = {"strategy": s.name, "symbol": symbol, "timeframe": s.timeframe, "bar_ts": last["ts"],
                 "price": last["close"], "action": sig["action"], "stop": sig["stop"], "target": sig["target"],
                 "reason": sig["reason"], "logged_at": int(time.time())}
        if _log_signal(entry):
            new_signal = entry
    item = {
        "id": f"{s.name}:{symbol}", "strategy": s.name, "symbol": symbol, "timeframe": s.timeframe, "mode": s.mode,
        "description": s.description, "params": s.params,
        "price": last["close"], "price_ts": last["ts"] + data.timeframe_ms(s.timeframe) - 1, "candle": None,
        "state": label, "fresh_signal": fresh, "signal": sig,
        "open_trade": None,
        "metrics": bt["all"], "out_of_sample": bt["out_of_sample"], "equity_curve": bt["equity_curve"],
        "trades": [t for t in trades if t["exit_reason"] != "end"][-100:][::-1],
        "bars": bt["bars"], "from_ts": bt["from_ts"], "to_ts": bt["to_ts"],
    }
    if open_trade:
        item["open_trade"] = {"side": open_trade["side"], "entry": open_trade["entry"],
                              "entry_ts": open_trade["entry_ts"], "unrealized_pct": None}
        _mark(item, last["close"])
    # A signal on the last closed candle fills at the NEXT candle's open. Until that candle's
    # first tick arrives the fill price is unknown, so the item carries a pending action.
    next_open = last["ts"] + data.timeframe_ms(s.timeframe)
    item["pending"] = None
    item["last_exit"] = None
    if label in ("LONG signal", "SHORT signal"):
        item["pending"] = {"kind": "entry", "side": sig["action"], "at_ts": next_open,
                           "stop": sig["stop"], "target": sig["target"]}
    elif label == "EXIT signal":
        item["pending"] = {"kind": "exit", "side": position, "at_ts": next_open}
    return item, new_signal


def _apply_pending(item: Dict, candle: Optional[Dict]) -> None:
    """Fill a pending simulated entry/exit at the open of the candle that follows the signal."""
    pend = item.get("pending")
    if not pend or not candle or candle.get("open_ts") != pend["at_ts"]:
        return
    price = candle["open"]
    if pend["kind"] == "entry":
        item["open_trade"] = {"side": pend["side"], "entry": price, "entry_ts": candle["open_ts"],
                              "unrealized_pct": None, "just_entered": True}
    else:
        ot = item.get("open_trade")
        if ot:
            d = 1 if ot["side"] == "long" else -1
            item["last_exit"] = {"side": ot["side"], "entry": ot["entry"], "exit": price, "exit_ts": candle["open_ts"],
                                 "pnl_pct": round((price - ot["entry"]) / ot["entry"] * 100 * d, 2)}
        item["open_trade"] = None
    item["pending"] = None
    _mark(item, candle["close"])


def _mark(item: Dict, price: float) -> None:
    item["price"] = price
    ot = item.get("open_trade")
    if ot:
        d = 1 if ot["side"] == "long" else -1
        ot["unrealized_pct"] = round((price - ot["entry"]) / ot["entry"] * 100 * d, 2)


def scan_active(cfg: Dict) -> Dict:
    """One-off evaluation of every active pair (used by `strat scan`)."""
    rows, errors = [], []
    for a in load_active():
        try:
            s = spec.get(a["strategy"])
            item, _ = evaluate(s, a["symbol"], _load_candles(a["symbol"], s.timeframe), cfg)
            rows.append(item)
        except Exception as e:  # noqa: BLE001
            errors.append({"strategy": a["strategy"], "symbol": a["symbol"], "error": str(e)})
    return {"rows": rows, "errors": errors, "signal_log": signal_log(50)}


# ----------------------------------------------------------------- live engine

class Live:
    def __init__(self, cfg: Dict):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.items: Dict[str, Dict] = {}
        self.candles: Dict[Tuple[str, str], List[dict]] = {}
        self.forming: Dict[Tuple[str, str], Dict] = {}
        self.subscribers: List[queue.Queue] = []
        self.ws = {"connected": False, "streams": [], "last_message_at": None}
        self._sock: Optional[WebSocket] = None
        self._streams_key = ""
        self._active_mtime = 0.0
        self._last_tick: Dict[str, float] = {}
        self._bt_cache: Dict[Tuple[str, str, int], Dict] = {}
        self.trader = trader.Trader(cfg, publish=self.publish)
        self.live_positions: List[Dict] = []
        self.ccxt_status = {"installing": False, "error": None}
        self._exchanges: Optional[List[Dict]] = None

    # ---- pub/sub
    def publish(self, event: str, payload) -> None:
        msg = f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n"
        with self.lock:
            subs = list(self.subscribers)
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:
                pass

    def snapshot(self) -> Dict:
        with self.lock:
            active = []
            for a in load_active():
                key = f"{a['strategy']}:{a['symbol']}"
                item = self.items.get(key)
                if item is None:
                    item = {"id": key, "strategy": a["strategy"], "symbol": a["symbol"], "state": "Loading",
                            "timeframe": None, "mode": None, "price": None, "candle": None, "fresh_signal": False,
                            "signal": None, "open_trade": None, "pending": None, "last_exit": None}
                live = {k: v for k, v in item.items() if k not in BACKTEST_FIELDS}  # backtest lives in the Library
                trade = {"connection": None, "mode": "off", "ai_filter": False, **(a.get("trade") or {})}
                active.append({**live, "activated_at": a.get("activated_at"), "trade": trade,
                               "ai": self.ai_stats(key) if trade.get("ai_filter") else None})
            ws = dict(self.ws)
        return {"server_time": int(time.time()), "ws": ws, "active": active, "library": _library(),
                "signal_log": signal_log(), "trading": self.trading_snapshot()}

    # ---- evaluation
    def _refresh_pair(self, symbol: str, timeframe: str) -> None:
        candles = _load_candles(symbol, timeframe)
        with self.lock:
            self.candles[(symbol, timeframe)] = candles
        self._recompute(symbol, timeframe)

    def _recompute(self, symbol: str, timeframe: str) -> None:
        with self.lock:
            candles = list(self.candles.get((symbol, timeframe), []))
            forming = self.forming.get((symbol, timeframe))
        if not candles:
            return
        for a in load_active():
            if a["symbol"] != symbol:
                continue
            try:
                s = spec.get(a["strategy"])
            except spec.SpecError:
                continue
            if s.timeframe != timeframe:
                continue
            try:
                item, new_sig = evaluate(s, symbol, candles, self.cfg)
            except Exception as e:  # noqa: BLE001
                item, new_sig = {"id": f"{s.name}:{symbol}", "strategy": s.name, "symbol": symbol,
                                 "timeframe": timeframe, "state": "Error", "error": str(e)}, None
            if forming:
                item["candle"] = forming
                _mark(item, forming["close"])
                item["price_ts"] = forming.get("price_ts")
                _apply_pending(item, forming)
            with self.lock:
                self.items[item["id"]] = item
            if new_sig:
                self.publish("signal", new_sig)
                self._dispatch(s, a, new_sig)

    # ---- trading
    def _dispatch(self, s: spec.Strategy, active_entry: Dict, sig: Dict) -> None:
        settings = active_entry.get("trade") or {}
        if settings.get("mode", "off") == "off":
            return
        v1 = signals.make(s.name, s.version, sig["symbol"], data.timeframe_ms(s.timeframe), s.timeframe,
                          sig["bar_ts"], sig["action"], sig["price"], sig["stop"], sig["target"], sig["reason"])

        review = None
        if settings.get("ai_filter"):
            with self.lock:
                candles = list(self.candles.get((sig["symbol"], s.timeframe), []))
            ctx = {**self.trader._ctx(), "limits": self.cfg["limits"]}
            review = lambda v: ai_filter.review(v, s, candles, ctx, self.cfg)  # noqa: E731

        def run():
            try:
                self.trader.handle_signal(v1, settings, s.risk, review=review)
            except Exception as e:  # noqa: BLE001 - never let a trading error kill the live loop
                self.publish("trade", trader._journal("failed", signal=v1["id"], error=str(e)))
            self.publish("state", self.snapshot())

        threading.Thread(target=run, daemon=True).start()

    def trading_snapshot(self) -> Dict:
        summ = self.trader.summary()
        live = {f"{p['connection']}:{p['symbol']}": p.get("live") for p in self.live_positions}
        for pos in summ["positions"]:
            pos["live"] = live.get(f"{pos['connection']}:{pos['symbol']}")
        from .adapters import ccxt_connector, local_adapters
        summ["ccxt"] = {"installed": ccxt_connector.ccxt_available(), **self.ccxt_status}
        summ["ai_filter"] = {"available": bool(ai_filter.available()), "settings": ai_filter.config(self.cfg),
                             "stats": self.ai_stats(), "recent": ai_filter.reviews(30)}
        summ["local_adapters"] = local_adapters()
        return summ

    def ai_stats(self, item_id: Optional[str] = None) -> Dict:
        """Approved vs vetoed signals, scored by what they did in the rule-based simulation."""
        with self.lock:
            sims = {k: v.get("trades") or [] for k, v in self.items.items()}
            tfs = {k: data.timeframe_ms(v["timeframe"]) for k, v in self.items.items() if v.get("timeframe")}
        rows = [r for r in ai_filter.reviews(1000) if item_id is None or f"{r['strategy']}:{r['symbol']}" == item_id]
        return ai_filter.stats(rows, sims, tfs)

    def reconcile_loop(self) -> None:
        while True:
            try:
                if self.trader.positions():
                    before = len(self.trader.positions())
                    self.live_positions = self.trader.reconcile()
                    self.publish("positions", {"positions": self.live_positions})
                    if len(self.trader.positions()) != before:
                        self.publish("state", self.snapshot())
                else:
                    self.live_positions = []
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            time.sleep(15)

    def install_ccxt(self) -> None:
        from .adapters import ccxt_connector
        self.ccxt_status = {"installing": True, "error": None}
        self.publish("state", self.snapshot())
        try:
            ccxt_connector.ensure_ccxt()
            self.ccxt_status = {"installing": False, "error": None}
        except Exception as e:  # noqa: BLE001
            self.ccxt_status = {"installing": False, "error": str(e)}
        self._exchanges = None
        self.publish("state", self.snapshot())

    def exchanges(self) -> Dict:
        from .adapters import ccxt_connector, local_adapters
        installed = ccxt_connector.ccxt_available()
        if installed and self._exchanges is None:
            self._exchanges = ccxt_connector.futures_exchanges()
        return {"ccxt_installed": installed, **self.ccxt_status, "exchanges": self._exchanges or [],
                "local_adapters": local_adapters()}

    def set_trade_settings(self, strategy: str, symbol: str, connection: Optional[str], mode: str,
                           ai: Optional[bool] = None) -> Dict:
        return set_trade_settings(strategy, symbol, connection, mode, source="dashboard", ai=ai)

    def sync_active(self) -> None:
        """(Re)load the active set: fetch history for new pairs, drop removed ones, restart the stream."""
        act = load_active()
        pairs = set()
        for a in act:
            try:
                pairs.add((a["symbol"], spec.get(a["strategy"]).timeframe))
            except spec.SpecError:
                pass
        ids = {f"{a['strategy']}:{a['symbol']}" for a in act}
        with self.lock:
            for k in list(self.items):
                if k not in ids:
                    del self.items[k]
            missing = [p for p in pairs if p not in self.candles or not any(
                k.endswith(":" + p[0]) and k in self.items for k in ids)]
        self.publish("state", self.snapshot())
        for symbol, tf in missing:
            try:
                self._refresh_pair(symbol, tf)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        streams = sorted(f"{sym.lower()}@kline_{tf}" for sym, tf in pairs)
        key = "/".join(streams)
        if key != self._streams_key:
            self._streams_key = key
            with self.lock:
                self.ws["streams"] = streams
            if self._sock:
                self._sock.close()  # the stream loop reconnects with the new streams
        self.publish("state", self.snapshot())

    def watch_active_file(self) -> None:
        path = state.home() / ACTIVE
        while True:
            try:
                m = path.stat().st_mtime if path.exists() else 0.0
                if m != self._active_mtime:
                    self._active_mtime = m
                    self.sync_active()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            time.sleep(2)

    def stream_loop(self) -> None:
        backoff = 1
        while True:
            key = self._streams_key
            if not key:
                time.sleep(1)
                continue
            try:
                self._sock = WebSocket(WS_BASE + key)
                with self.lock:
                    self.ws["connected"] = True
                self.publish("ws", {"connected": True})
                backoff = 1
                # catch up on candles that closed while disconnected
                for sym, tf in {tuple(s.split("@kline_")) for s in key.split("/")}:
                    self._refresh_pair(sym.upper(), tf)
                self.publish("state", self.snapshot())
                for msg in self._sock.messages():
                    if key != self._streams_key:
                        break
                    self._on_message(msg)
            except Exception:  # noqa: BLE001 - network errors: reconnect
                pass
            finally:
                if self._sock:
                    self._sock.close()
                self._sock = None
                with self.lock:
                    self.ws["connected"] = False
                self.publish("ws", {"connected": False})
            if key == self._streams_key:  # dropped, not a deliberate restart
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)

    def _on_message(self, msg: str) -> None:
        d = json.loads(msg).get("data", {})
        k = d.get("k")
        if not k:
            return
        symbol, tf = k["s"].upper(), k["i"]
        now = time.time()
        candle = {"open_ts": k["t"], "close_ts": k["T"] + 1, "open": float(k["o"]), "high": float(k["h"]),
                  "low": float(k["l"]), "close": float(k["c"]), "price_ts": d.get("E", int(now * 1000))}
        filled: List[str] = []
        with self.lock:
            self.ws["last_message_at"] = int(now)
            self.forming[(symbol, tf)] = candle
            ids = [i for i, it in self.items.items() if it.get("symbol") == symbol and it.get("timeframe") == tf]
            for i in ids:
                self.items[i]["candle"] = candle
                self.items[i]["price_ts"] = candle["price_ts"]
                was_pending = self.items[i].get("pending")
                _mark(self.items[i], candle["close"])
                _apply_pending(self.items[i], candle)
                if was_pending and not self.items[i].get("pending"):
                    filled.append(i)
        if k.get("x"):  # candle closed: append it and evaluate immediately
            closed = {"ts": k["t"], "open": float(k["o"]), "high": float(k["h"]), "low": float(k["l"]),
                      "close": float(k["c"]), "volume": float(k["v"])}
            with self.lock:
                buf = self.candles.setdefault((symbol, tf), [])
                if not buf or buf[-1]["ts"] < closed["ts"]:
                    buf.append(closed)
                    del buf[:-BARS]
                self.forming.pop((symbol, tf), None)
            self._recompute(symbol, tf)
            self.publish("state", self.snapshot())
            return
        if filled:  # a simulated entry/exit just filled at this candle's open: push full state
            self.publish("state", self.snapshot())
        for i in ids:
            if now - self._last_tick.get(i, 0) >= 0.5:
                self._last_tick[i] = now
                with self.lock:
                    it = self.items[i]
                    payload = {"id": i, "symbol": symbol, "price": it["price"], "price_ts": candle["price_ts"],
                               "candle": candle, "open_trade": it.get("open_trade")}
                self.publish("tick", payload)

    # ---- library backtest on demand
    def library_backtest(self, strategy: str, symbol: str) -> Dict:
        s = spec.get(strategy)
        symbol = symbol.upper()
        candles = _load_candles(symbol, s.timeframe)
        key = (s.name, symbol, candles[-1]["ts"])
        if key not in self._bt_cache:
            item, _ = evaluate(s, symbol, candles, self.cfg, log=False)
            self._bt_cache[key] = {k: item[k] for k in ("strategy", "symbol", "timeframe", "metrics", "out_of_sample",
                                                        "equity_curve", "trades", "bars", "from_ts", "to_ts",
                                                        "params", "state", "signal", "open_trade")}
        return self._bt_cache[key]

    def start(self) -> None:
        threading.Thread(target=self.watch_active_file, daemon=True).start()
        threading.Thread(target=self.stream_loop, daemon=True).start()
        threading.Thread(target=self.reconcile_loop, daemon=True).start()


# ----------------------------------------------------------------- HTTP

class _Handler(BaseHTTPRequestHandler):
    live: Live
    token: str = ""
    port: int = 0
    protocol_version = "HTTP/1.1"

    def _host_ok(self) -> bool:
        """Only answer requests addressed to this machine (blocks DNS-rebinding attacks)."""
        host = (self.headers.get("Host") or "").lower()
        return host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}")

    def _token_ok(self) -> bool:
        """POSTs must carry the per-run token embedded in the page. Other websites cannot read it,
        and the custom header cannot be sent cross-site without a CORS preflight we never answer."""
        return pysecrets.compare_digest(self.headers.get("X-Stratbook-Token") or "", self.token)

    def log_message(self, *args):
        pass

    def _json(self, code: int, obj) -> None:
        body = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._host_ok():
            return self._json(403, {"error": "forbidden"})
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path in ("/", "/index.html"):
            body = HTML.read_text().replace(
                "</head>", f'<meta name="stratbook-token" content="{self.token}">\n</head>', 1).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/state":
            self._json(200, self.live.snapshot())
        elif u.path == "/api/backtest":
            try:
                self._json(200, self.live.library_backtest(q.get("strategy", ""), q.get("symbol", "BTCUSDT")))
            except Exception as e:  # noqa: BLE001
                self._json(400, {"error": str(e)})
        elif u.path == "/api/exchanges":
            self._json(200, self.live.exchanges())
        elif u.path == "/api/events":
            self._events()
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if not (self._host_ok() and self._token_ok()):
            return self._json(403, {"error": "this page is out of date. Reload the dashboard page and try again"})
        u = urllib.parse.urlparse(self.path)
        T = self.live.trader
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if u.path == "/api/activate":
                res = activate(body["strategy"], body["symbol"])
            elif u.path == "/api/deactivate":
                res = deactivate(body["strategy"], body["symbol"])
            elif u.path == "/api/connections/add":
                secret = {k: body[k] for k in ("api_key", "secret", "password") if body.get(k)}
                return self._json(200, T.add_connection(body.get("name", ""), body, secret))
            elif u.path == "/api/connections/test":
                return self._json(200, T.test_connection(body["name"]))
            elif u.path == "/api/connections/remove":
                T.remove_connection(body["name"])
                return self._json(200, {"ok": True})
            elif u.path == "/api/ccxt/install":
                threading.Thread(target=self.live.install_ccxt, daemon=True).start()
                return self._json(202, {"ok": True})
            elif u.path == "/api/trade-settings":
                res = self.live.set_trade_settings(body["strategy"], body["symbol"], body.get("connection"),
                                                   body.get("mode", "off"), body.get("ai_filter"))
                self.live.publish("state", self.live.snapshot())
                return self._json(200, res)
            elif u.path == "/api/approvals/decide":
                res = T.decide(body["id"], bool(body.get("approve")))
                self.live.publish("state", self.live.snapshot())
                return self._json(200, res)
            elif u.path == "/api/kill":
                res = T.kill(bool(body.get("on")))
                self.live.publish("state", self.live.snapshot())
                return self._json(200, res)
            else:
                return self._json(404, {"error": "not found"})
            threading.Thread(target=self.live.sync_active, daemon=True).start()
            self._json(200, {"ok": True, "active": res["active"]})
        except Exception as e:  # noqa: BLE001
            self._json(400, {"error": str(e)})

    def _events(self):
        q: queue.Queue = queue.Queue(maxsize=500)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        with self.live.lock:
            self.live.subscribers.append(q)
        try:
            first = f"event: state\ndata: {json.dumps(self.live.snapshot(), default=str)}\n\n"
            self.wfile.write(first.encode())
            self.wfile.flush()
            while True:
                try:
                    msg = q.get(timeout=15)
                except queue.Empty:
                    msg = ": keep-alive\n\n"
                self.wfile.write(msg.encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with self.live.lock:
                if q in self.live.subscribers:
                    self.live.subscribers.remove(q)


def _page_token() -> str:
    """Token the dashboard page must send with every action. Kept across restarts (owner-only
    file) so an open tab keeps working after the dashboard is restarted."""
    import os
    path = state.home() / "page-token"
    if path.exists() and len(path.read_text().strip()) >= 32:
        return path.read_text().strip()
    token = pysecrets.token_urlsafe(32)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)
    return token


def serve(cfg: Dict, host: str, port: int, open_browser: bool) -> None:
    url = f"http://{host}:{port}"
    live = Live(cfg)
    handler = type("Handler", (_Handler,), {"live": live, "token": _page_token(), "port": port})
    try:
        server = ThreadingHTTPServer((host, port), handler)
    except OSError:  # already running: just show it
        print(json.dumps({"dashboard": url, "already_running": True}), flush=True)
        if open_browser:
            webbrowser.open(url)
        return
    server.daemon_threads = True

    def quiet_errors(request, client_address):  # a browser tab closing mid-request is normal
        import sys as _sys
        if not isinstance(_sys.exc_info()[1], (ConnectionResetError, BrokenPipeError)):
            ThreadingHTTPServer.handle_error(server, request, client_address)

    server.handle_error = quiet_errors
    live.start()
    print(json.dumps({"dashboard": url, "active": load_active()}), flush=True)
    if open_browser:
        webbrowser.open(url)
    server.serve_forever()
