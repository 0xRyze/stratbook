import pytest

from strat.spec import SpecError, discover, load_strategy, normalize_signal


def test_repo_strategies_load():
    found = discover()
    assert "donchian-breakout" in found
    for folder in found.values():
        load_strategy(folder)


def test_agentic_mode_removed(strategy_factory):
    with pytest.raises(SpecError, match="mode"):
        strategy_factory(mode="agentic", skill=True)


def test_bad_risk_rejected(strategy_factory):
    with pytest.raises(SpecError, match="risk_per_trade_pct"):
        strategy_factory(risk={"risk_per_trade_pct": 50})


def test_signal_normalized():
    assert normalize_signal({"action": "LONG", "stop": "9"}) == {"action": "long", "stop": 9.0, "target": None,
                                                                 "reason": ""}
    with pytest.raises(SpecError):
        normalize_signal({"action": "buy"})
