"""Local state: config, ledger, intents and the append-only journal.

Everything lives in ``$STRAT_HOME`` (default ``~/.stratbook``) so each trader's state stays
on their machine and the dashboard shows the same data whatever folder the agent runs in.
"""
import copy
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List

try:
    import yaml
except ImportError:  # zero-dependency fallback
    from . import miniyaml as yaml  # type: ignore

DEFAULT_CONFIG = {
    "data": {"source": "binance"},
    "account": {"starting_equity_usd": 10000.0},
    # Hard limits. They apply to every strategy, on top of each strategy's own risk block.
    "limits": {
        "max_risk_per_trade_usd": 100.0,
        "max_notional_usd": 5000.0,
        "max_open_positions": 3,
        "max_daily_loss_usd": 300.0,
        "max_orders_per_hour": 20,
        "allowed_symbols": [],  # empty = any symbol
    },
    "execution": {
        # Entries are limit orders that only fill within this % of the current price (the rest is
        # cancelled), so a thin or jumpy order book can never give a terrible fill.
        "max_slippage_pct": 0.2,
        # Skip an entry if, by the time it is placed (e.g. after an AI review or your approval),
        # price has moved more than this fraction of the stop distance away from the signal price.
        "max_signal_drift": 0.5,
        "fee_bps": 0.0,  # set e.g. 10 (0.1%) to include exchange fees
        "slippage_bps": 0.0,  # set e.g. 5 (0.05%) to include slippage
        "intent_ttl_minutes": 15,
    },
    # AI filter: Claude reviews each entry signal (approve / half / veto) before it is traded.
    "ai_filter": {
        "model": "sonnet",            # any Claude model alias or name
        "fallback_model": "haiku",
        "timeout_seconds": 120,
        "on_failure": "skip",         # skip (safe) | trade (as if approved) when Claude can't answer
        "web_search": True,
        "news_search_min_timeframe": "15m",  # faster strategies skip the news search (~5 s instead of ~15 s)
        "fast_effort": "low",         # thinking effort on those fast timeframes (low/medium/high): ~1-1.5 s faster
        "max_budget_usd": 0.25,       # cost cap per review
    },
}


def home() -> Path:
    p = Path(os.environ.get("STRAT_HOME", Path.home() / ".stratbook"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def config_path() -> Path:
    return home() / "config.yaml"


def load_config() -> Dict[str, Any]:
    p = config_path()
    user = yaml.safe_load(p.read_text()) if p.exists() else {}
    return _deep_merge(DEFAULT_CONFIG, user or {})


def init_config(force: bool = False) -> Path:
    p = config_path()
    if p.exists() and not force:
        return p
    p.write_text(
        "# stratbook config. Hard limits here override every strategy.\n"
        + yaml.safe_dump(DEFAULT_CONFIG, sort_keys=False)
    )
    return p


# ---------------------------------------------------------------- JSON helpers

def read_json(name: str, default: Any) -> Any:
    p = home() / name
    if not p.exists():
        return default
    return json.loads(p.read_text())


def write_json(name: str, data: Any) -> None:
    p = home() / name
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
    tmp.replace(p)


@contextmanager
def lock() -> Iterator[None]:
    """A lock file so two agent runs never trade at the same time."""
    p = home() / "lock"
    deadline = time.time() + 30
    while True:
        try:
            fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - p.stat().st_mtime > 120:  # stale lock
                    p.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.time() > deadline:
                raise RuntimeError(f"another strat run holds {p}")
            time.sleep(0.2)
    try:
        yield
    finally:
        try:
            p.unlink()
        except FileNotFoundError:
            pass


# ---------------------------------------------------------------- journal

def journal(event: str, **fields: Any) -> dict:
    entry = {"at": int(time.time()), "event": event, **fields}
    with open(home() / "journal.jsonl", "a") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry


def read_journal() -> List[dict]:
    p = home() / "journal.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
