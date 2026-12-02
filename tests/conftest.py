import math
import textwrap

import pytest


@pytest.fixture(autouse=True)
def strat_home(tmp_path, monkeypatch):
    home = tmp_path / ".strat"
    monkeypatch.setenv("STRAT_HOME", str(home))
    return home


def make_candles(n=400, start=100.0, tf_ms=3_600_000, wave=True):
    out, price = [], start
    for i in range(n):
        drift = 0.6 * math.sin(i / 15.0) if wave else 0.1
        o = price
        c = max(1.0, o + drift)
        out.append({"ts": i * tf_ms, "open": o, "high": max(o, c) + 0.5, "low": min(o, c) - 0.5,
                    "close": c, "volume": 1.0})
        price = c
    return out


@pytest.fixture
def candles():
    return make_candles()


@pytest.fixture
def strategy_factory(tmp_path):
    """Create a throwaway strategy folder from a signal body."""
    def make(name="t-strat", body="return {'action': 'hold'}", mode="algo", risk=None, lookback=50,
             skill=False, extra=""):
        folder = tmp_path / "strategies" / name
        folder.mkdir(parents=True)
        risk = risk or {"risk_per_trade_pct": 1.0, "max_leverage": 1.0, "allow_short": True}
        risk_yaml = "\n".join(f"  {k}: {str(v).lower() if isinstance(v, bool) else v}" for k, v in risk.items())
        (folder / "strategy.yaml").write_text(
            f"name: {name}\nmode: {mode}\nmarkets: [TESTUSDT]\ntimeframe: 1h\nlookback: {lookback}\n"
            f"params: {{}}\nrisk:\n{risk_yaml}\n")
        (folder / "signal.py").write_text(
            textwrap.dedent(extra) + "\ndef generate(candles, params, position):\n    " + body + "\n")
        if skill:
            (folder / "SKILL.md").write_text("# review\n")
        from strat.spec import load_strategy
        return load_strategy(folder)
    return make
