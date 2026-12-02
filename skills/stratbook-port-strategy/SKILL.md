---
name: stratbook-port-strategy
description: Convert an existing strategy (TradingView Pine Script, freqtrade, backtrader, Python, or a written description) into a stratbook strategy. Use when the user pastes or links a strategy from another platform.
---

# Porting a strategy into stratbook

1. **Check the license first.** Open-source Pine scripts are usually MPL-2.0; freqtrade
   strategies are often GPL-3.0; protected/invite-only scripts cannot be copied. Put the
   original license in `license:` and the link in `source_url:`. If the license is unclear
   or does not allow redistribution, re-implement the idea in your own words and code, and
   credit the source.
2. **Extract the rules** in plain language: entry long, entry short, exits, stop, target,
   filters, timeframe. Write them into README.md.
3. **Translate** to `signal.py` following the stratbook-new-strategy skill.
4. **Remove look-ahead and repainting**, the most common porting bugs:
   - Pine `security()` / `request.security()` with `lookahead_on`, or higher-timeframe data
     used before that bar closed.
   - Pine `strategy.entry` filling on the same bar's close: in stratbook, a signal on bar i
     fills at bar i+1's open.
   - freqtrade `shift(-1)` or anything indexing future rows.
   - Pivots/zigzag that confirm N bars later: only use them after confirmation.
5. **Map position logic.** Pine `strategy.exit(stop=, limit=)` becomes `stop`/`target`.
   Pyramiding and partial exits are not supported in v0; note this in README.md.
6. **Validate and backtest**: `strat validate <name>` then `strat backtest <name> --write`.
   Compare with the original platform's results if the user has them, and explain
   differences (costs, fill timing, data source).
