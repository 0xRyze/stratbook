# fast-ema-1m (for testing)

A fast EMA 5/13 crossover on 1-minute candles. It signals every few minutes, which makes
it useful for watching the live dashboard, alerts and the trading flow work end to end.

It is **not** a strategy to trade: backtests exclude fees, and on 1-minute candles real
exchange fees (about 0.1% per side on Binance spot) are larger than most of its moves.
