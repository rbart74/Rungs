# Binance spot trading bot

A small, readable Python bot for Binance **spot** markets. It trades a moving-average
crossover with an RSI filter and has a stop-loss and take-profit on every position.

> **Risk warning.** Trading bots lose money as easily as they make it. Past backtest
> results do not predict future returns. Go through the steps in order: backtest, then
> paper, then testnet. Only go live with money you can afford to lose.

## Setup

```bash
cd binance-bot
python3 -m pip install -r requirements.txt
cp .env.example .env   # add keys only for testnet/live
```

## Modes

| Mode | Market data | Orders | Keys needed |
|------|-------------|--------|-------------|
| `backtest` | Real historical candles | Simulated | No |
| `paper` | Real-time live prices | Simulated | No |
| `testnet` | Binance testnet | Real orders, fake money | Testnet keys |
| `live` | Binance | **Real orders, real money** | Live keys + `--i-understand-the-risk` |

```bash
python main.py backtest --symbol BTCUSDT --interval 1h --days 180
python main.py paper    --symbol ETHUSDT --interval 15m --balance 1000
python main.py testnet  --symbol BTCUSDT --interval 1m
python main.py live     --symbol BTCUSDT --interval 1h --max-quote 50 --i-understand-the-risk
```

`python main.py -h` lists every option.

## Strategy

* **Buy** when the fast SMA (default 9) crosses above the slow SMA (default 21), unless
  RSI(14) is above `--rsi-max` (default 70, which means overbought).
* **Sell** when the fast SMA crosses back below the slow SMA, or when the price hits the
  stop-loss (`--stop-loss 0.03` = 3%) or take-profit (`--take-profit 0.06` = 6%).
* It uses only closed candles, holds at most one position, and spends
  `min(balance × --trade-fraction, --max-quote)` per buy.
* Quantities are rounded to the symbol's `LOT_SIZE` step and checked against `NOTIONAL`.

To try your own idea, write a class with a `signal(closes) -> "BUY" | "SELL" | "HOLD"`
method and a `warmup` property in `bot/strategy.py`. The backtester and live loop both use it.

## Safety notes

* Create API keys with **Spot trading only, no withdrawals**, and restrict them to your IP.
* An open position is saved to `state_<mode>.json`, so a restart picks it up. Stopping
  the bot with Ctrl+C does **not** sell. Close the position yourself on Binance if you want out.
* Stops are checked each poll (60 s at most) using market orders. They are not
  exchange-side stop orders, so a fast move between polls can fill worse than the stop level.
* Binance is restricted in some countries (e.g. the US uses binance.us, which has a
  different API host). Check that you're allowed to use it.

## Tests

```bash
python3 -m pytest -q
```
