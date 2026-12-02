---
name: stratbook-trade
description: Trading stratbook signals on an exchange (crypto futures via CCXT, or a local broker adapter). Use when the user wants to connect an exchange or broker, trade signals automatically or with approval, check positions or trades, or stop all trading.
---

# Trading stratbook signals

Trading is set up and controlled **in the stratbook dashboard**, not in this chat.
You explain, guide and report; the user connects and decides in the dashboard.

`STRAT="python3 <this skill's base directory>/../../bin/strat"`

## Never handle API keys

- Never ask for, read, store or repeat API keys, secrets or passphrases.
- If the user pastes a key into the chat: do not use it. Tell them plainly that it has
  now been exposed, that they should **delete that key at the exchange and create a new
  one**, and enter the new one only in the dashboard.
- Keys entered in the dashboard go to the macOS Keychain (or an owner-only private file on
  other systems) on their own computer. stratbook and Claude never see them.

## Connecting an exchange: guide the user to the dashboard

1. Make sure the dashboard is running: `$STRAT dashboard --open` (in the background).
2. Tell them: open the **Trading** tab, then **Connect exchange**. On first use it installs
   exchange support (CCXT, one time, about a minute).
3. Explain, in plain words, before they create keys at their exchange:
   - Start on **testnet** (fake money). Binance, Bybit and OKX all have one.
   - Create a **trade-only** key with **withdrawals disabled**; restrict it to their IP if
     the exchange allows it.
   - Leverage **1x** and **isolated** margin are the defaults. Futures can lose more than
     spot: higher leverage brings the liquidation price closer.
4. Brokers CCXT does not cover: a local adapter. Copy `src/strat/adapters/TEMPLATE.py` to
   `~/.stratbook/adapters/<name>.py` and implement it (you may help write the code, but the
   keys still go only into the dashboard).

## Turning trading on or off for a strategy

The user can do it in the dashboard (active strategy → Trading), or ask you:

```
$STRAT trade <strategy> --symbol BTCUSDT --mode off          # always fine: reduces risk
$STRAT trade <strategy> --symbol BTCUSDT --mode ask [--connection <name>]
$STRAT trade <strategy> --symbol BTCUSDT --mode auto --confirm-auto [--connection <name>]
```

- Only change modes when the user asks. Never switch anything on by yourself.
- **Auto needs an explicit yes in the chat first.** Before running it, tell the user which
  exchange it is and whether it is **real money or testnet/demo** (see `$STRAT trading`),
  that orders will be placed without asking, and the risk limits that apply. Only after they
  confirm, run it with `--confirm-auto`.
- The strategy must be active, and an exchange must already be connected in the dashboard.
- A running dashboard shows the change within a couple of seconds, and the activity log
  records that it came from Claude.

| Mode | What happens on a signal |
|---|---|
| Off (default) | Nothing is traded. |
| Ask me | Every entry waits for Approve / Skip in the dashboard (with a notification). It expires with the signal. |
| Auto | Entries are placed immediately. |

Exits of positions stratbook opened are always placed immediately, and every position gets
its stop-loss **on the exchange** the moment it opens (if the exchange refuses the stop, the
position is closed at once). Hard limits from `~/.stratbook/config.yaml` apply to every order:
risk per trade, max position size, max open positions, max daily loss, orders per hour,
allowed symbols.

## AI filter (Claude reviews each entry)

With the AI filter on, every ENTRY signal of that strategy is reviewed by Claude before it is
traded: one news search, unusual move size, upcoming events, market-wide moves. The answer is
approve, half size or veto, with a one-sentence reason. Exits are never reviewed. Each review
runs on the user's own Claude login (Sonnet by default), takes about 5-20 seconds and costs
roughly $0.02-0.04. If Claude cannot answer, the trade is skipped (config `ai_filter.on_failure`).

```
$STRAT trade <strategy> --symbol BTCUSDT --mode ask --ai-filter on    # or off
$STRAT ai-review <strategy> --symbol BTCUSDT --side long              # dry run now, places no order
```

Before switching it on, tell the user the cost and that it is an experiment: the dashboard
shows whether vetoed signals would have lost (the filter helped) or won (it hurt). On fast
strategies (1m) it can mean dozens of reviews a day per market.

## Reporting (read-only commands you may run)

```
$STRAT trading      # connections (never keys), open positions, pending approvals, recent activity
```

Explain positions and the activity log in plain words: what opened, what closed with what
result, what was rejected and why.

## Stopping everything

If the user wants to stop, or anything looks wrong:
```
$STRAT kill         # skips pending approvals and closes every position stratbook opened
$STRAT unkill       # allow trading again
```
The dashboard has the same switch ("Stop all trading").

Backtests and signals are not promises. Trading futures can lose real money quickly; say so
when the user moves from testnet to a live connection.
