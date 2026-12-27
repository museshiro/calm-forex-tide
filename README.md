# Calm Forex Tide

[![make.fun bounty](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/museshiro/calm-forex-tide/rank.svg)](https://make.fun/bounty/predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/museshiro/calm-forex-tide/reward.svg)](https://make.fun/bounty/predicted-forex-week-01)

Entry for the make.fun bounty [predicted-forex-week-01](https://make.fun/bounty/predicted-forex-week-01): a live forex paper-trading bot on predicted.gg, scored by annualized MPPM (gamma=10) over five forex trading days.

## Strategy

The model only scores each pair: the fast/slow EMA gap of log price, normalised by recent volatility, for EUR-USD, GBP-USD, AUD-USD, USD-CAD and USD-CHF (Kraken-listed pairs on predicted.gg; prices from Kraken's public ticker). A weak score means no trade.

Every brake lives in plain code outside the model:

- $2,500 notional per pair, $7,500 gross exposure cap, at most 3 positions
- take-profit +0.25%, stop-loss -0.18% per position
- daily loss brake -$120 and profit lock +$180 (flatten and halt entries that New York day)
- at most 6 entries per day, 30-minute cooldown per pair after an exit
- flatten before the New Year/weekend closure and 30 minutes before the deadline
- no orders while the forex market is closed or in the daily rollover pause
- fail-safe: if the venue reports holdings the position parser cannot see, entries are skipped that cycle

## Files

- `bot.py` — the live bot (Python 3 standard library only). Env: `CT_API_KEY`, `RACE_COMMIT8`, `RACE_DEADLINE`, `BOT_STATE`.
- `bind.py` — places the resting bind order and writes `PREDICTED.json`.
- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output/PREDICTED.json`.
- `PREDICTED.json` — bind-by-receipt file linking this entry to the predicted.gg agent `calm-forex-tide`.

Every race order is tagged `mf1.<commit8>.<n>`.

## License

MIT. See [LICENSE](LICENSE).
