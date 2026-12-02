---
name: stratbook-new-strategy
description: Write a new stratbook strategy from an idea or a description of trading rules. Use when the user describes entry/exit rules and wants them turned into a strategy that can be backtested, shared and traded.
---

# Writing a stratbook strategy

## Folder

```
strategies/<name>/          # name: lowercase, digits, dashes; must match strategy.yaml
  strategy.yaml
  signal.py
  README.md                 # the idea in plain words, when it works, when it fails
  SKILL.md                  # optional: review guide for the AI filter
```

## strategy.yaml

```yaml
name: my-strategy
version: 0.1.0
author: <github handle>
license: Apache-2.0
description: One or two sentences.
mode: algo                 # rule-based (the only mode)
markets: [BTCUSDT, ETHUSDT]
timeframe: 4h              # 15m, 1h, 4h, 1d ...
lookback: 200              # closed bars passed to generate(); enough for the slowest indicator
params: { fast: 12, slow: 26 }
risk:
  risk_per_trade_pct: 1.0  # % of equity lost if the stop is hit, max 5
  max_leverage: 1.0
  allow_short: true
tags: [trend]
source_url: null           # link to the original idea if ported
```

## signal.py contract

```python
from strat.indicators import atr, closes, ema   # sma, rsi, highest, lowest, crossed_above/below

def generate(candles, params, position):
    # candles: list of CLOSED bars, oldest first: {ts, open, high, low, close, volume}
    # position: "long" | "short" | "flat"
    return {"action": "long" | "short" | "flat" | "hold",
            "stop": float | None, "target": float | None, "reason": "why"}
```

- `long`/`short` = be in that position (enter or flip). Every entry needs a `stop`.
- `flat` = exit or stay out. `hold` = change nothing.
- Pure function: no network, no files, no randomness, no global state between calls.
- Use only `candles` up to the last element. Never peek ahead.
- Return `hold` while indicators are warming up.

## Check it

```
strat validate my-strategy
strat backtest my-strategy --symbol BTCUSDT
strat backtest my-strategy --symbol BTCUSDT --param fast=20     # quick sensitivity check
strat backtest my-strategy --symbol BTCUSDT --write             # writes backtest.json for the PR
```

Report results honestly, including out-of-sample. Do not tune parameters until the
backtest looks good; a strategy that only works with one exact setting does not work.
