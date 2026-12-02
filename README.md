# stratbook

**An open library of trading strategies with a live signal dashboard, for people new to algo trading.**

Thousands of trading strategies exist, each locked to one platform. stratbook gives them one
portable format, watches the ones you choose live, and shows every signal the second a candle
closes. Claude Code (or Codex) is how you use it: you ask in plain words, it runs everything.
Trading the signals on an exchange is optional and fully under your control.

```
 strategies/<name>/        live dashboard                     optional: your exchange
 yaml + signal.py   ──►    Library · Active · Signal feed ──► stratbook.signal/v1 ──► CCXT connector
                           live prices over WebSocket          Off / Ask me / Auto      (or your local adapter)
                           signal at every candle close        hard risk limits         stop-loss on the exchange
```

- **Nothing to install.** Runs on the `python3` that ships with macOS and Linux, no packages.
- **Live, but only what you pick.** Activate a strategy on a market; it is watched over one
  Binance WebSocket and decides the moment each candle closes (1m to 1d alike).
- **Rule-based and reproducible.** `signal.py` is a pure function, so the backtest and the
  live dashboard make the same decision on the same candles.
- **A standard signal.** Every decision is a `stratbook.signal/v1` object, so anything can
  consume it: the dashboard, your own tools, or the built-in trader.
- **Safe trading, if you want it.** Keys only in the dashboard (stored in your OS keychain),
  testnet first, 1x isolated by default, stop-loss on the exchange, hard limits, kill switch.
- **Honest backtests.** Next-bar fills (no fees or slippage by default), stop-first when a bar touches
  both stop and target, and a separate untuned (out-of-sample) section.

## Get started (no coding, no terminal)

In Claude Code, type:

```
/plugin marketplace add 0xRyze/stratbook
/plugin install stratbook@stratbook
```

Then just ask:

- *"Open the stratbook dashboard"*: browse the strategy library with each strategy's results
  and activate the ones you want.
- *"Watch donchian-breakout on BTC and ETH"*: activated strategies are watched live over a
  WebSocket. Signals appear the second a candle closes, with live price, open trade P&L and
  full signal and trade history.
- *"Any trading signals right now?"*
- *"Which strategy has worked best on ETH?"*
- *"How do I trade these signals on Bybit testnet?"* (optional; you connect in the dashboard)

Nothing to install: it runs on the `python3` that ships with macOS and Linux and needs no
packages. Market data comes from public Binance candles, so no API key is needed. Your data
stays on your machine in `~/.stratbook`.

## Trading the signals (optional)

stratbook defines a standard signal (`stratbook.signal/v1`) and an adapter standard, and
ships one thin connector built on [CCXT](https://github.com/ccxt/ccxt): USDT perpetual
futures on ~60 exchanges, with testnets on Binance, Bybit, OKX and others. CCXT is
installed on your machine the first time you connect; it is not part of this repo.

1. In the dashboard, open **Trading → Connect exchange**. **Your keys go only there,
   never into Claude.** They are stored in your OS keychain on your computer.
2. Start on **testnet** with a **trade-only key, withdrawals disabled**.
3. On an active strategy choose **Off / Ask me / Auto**. Every position gets its stop-loss
   on the exchange immediately; if the exchange refuses the stop, the position is closed.
4. Hard limits (risk per trade, position size, open positions, daily loss, orders per hour,
   allowed symbols) and a **Stop all trading** kill switch apply to everything.

**AI filter (optional):** switch it on per strategy and Claude reviews every entry before it
is traded (news, unusual moves, upcoming events), answering approve, half size or veto. It runs
on your own Claude Code login (Sonnet by default, about $0.02-0.04 and 5-20 seconds per
review, skipped if Claude can't answer), and the dashboard scores it: did the vetoed signals
go on to lose (it helped) or win (it hurt)?

Broker not covered by CCXT? Copy `src/strat/adapters/TEMPLATE.py` to
`~/.stratbook/adapters/<name>.py`, implement it, and it appears in the dashboard.

## For developers

```bash
git clone https://github.com/0xRyze/stratbook && cd stratbook
python3 bin/strat list                    # works straight from the clone
python3 bin/strat dashboard --open
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]' && .venv/bin/pytest -q
```

Codex and other agents: `AGENTS.md` points them to the skills in `skills/`.

## Strategies

| name | mode | idea |
|---|---|---|
| `donchian-breakout` | algo | Turtle-style channel breakout, trailing exit channel |

The dashboard ranks them with costs included. Backtests are hypothetical and
include costs.

## Add a strategy

```
strategies/my-idea/
  strategy.yaml   # metadata, params, risk, mode
  signal.py       # def generate(candles, params, position) -> {"action", "stop", "target", "reason"}
  README.md
  SKILL.md        # optional: review guide for the AI filter (coming next)
```

Ask your agent to "write a stratbook strategy that..." or "port this Pine script to stratbook".
The `stratbook-new-strategy` and `stratbook-port-strategy` skills cover the details. Every pull request runs
`strat validate`, the tests and a backtest in CI.

## Commands (what Claude runs for you)

| command | what it does |
|---|---|
| `strat list` / `show` / `validate` | browse and check strategies |
| `strat backtest <name> [--symbol] [--param k=v] [--write]` | backtest with costs and an out-of-sample split |
| `strat signal <name> --symbol X` | current signal, no orders |
| `strat trading` / `kill` / `unkill` | trading status (no keys), stop or resume all trading |
| `strat activate <name> --symbol X` / `deactivate` / `active` | choose which strategies are watched live |
| `strat scan` | evaluate every active pair now |
| `strat dashboard [--open]` | live dashboard at http://127.0.0.1:8765 |

## Disclaimer

This is software for research and education, not financial advice. Backtests are hypothetical
and past results do not predict future returns. You are responsible for your own trading,
for following your broker's or prop firm's terms, and for local regulations.

Licensed under Apache-2.0. Strategies may carry their own license in `strategy.yaml`.
