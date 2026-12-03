"""Binance spot trading bot.

  python main.py backtest --symbol BTCUSDT --interval 1h --days 90
  python main.py paper    --symbol BTCUSDT --interval 15m
  python main.py testnet  --symbol BTCUSDT --interval 1m     # needs testnet keys
  python main.py live     --symbol BTCUSDT --interval 1h --i-understand-the-risk

Keys are read from BINANCE_API_KEY / BINANCE_API_SECRET (or a .env file).
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time

from bot.backtest import backtest
from bot.client import BinanceClient
from bot.strategy import SmaCrossStrategy
from bot.trader import INTERVAL_SECONDS, RiskConfig, Trader


def load_dotenv(path: str = ".env") -> None:
    if not os.path.exists(path):
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def fetch_history(client: BinanceClient, symbol: str, interval: str, days: int) -> list[dict]:
    step_ms = INTERVAL_SECONDS[interval] * 1000
    start = int(time.time() * 1000) - days * 86_400_000
    out: list[dict] = []
    while True:
        batch = client.klines(symbol, interval, limit=1000, start_time=start)
        if not batch:
            break
        out.extend(batch)
        start = batch[-1]["open_time"] + step_ms
        if len(batch) < 1000:
            break
    return out[:-1]  # drop the still-forming candle


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("mode", choices=["backtest", "paper", "testnet", "live"])
    p.add_argument("--symbol", default="BTCUSDT")
    p.add_argument("--interval", default="15m", choices=sorted(INTERVAL_SECONDS))
    p.add_argument("--fast", type=int, default=9, help="fast SMA period")
    p.add_argument("--slow", type=int, default=21, help="slow SMA period")
    p.add_argument("--rsi-max", type=float, default=70, help="skip buys above this RSI")
    p.add_argument("--trade-fraction", type=float, default=0.10, help="share of quote balance per buy")
    p.add_argument("--max-quote", type=float, default=100.0, help="max quote currency per buy")
    p.add_argument("--stop-loss", type=float, default=0.03, help="e.g. 0.03 = 3%%")
    p.add_argument("--take-profit", type=float, default=0.06, help="e.g. 0.06 = 6%%")
    p.add_argument("--days", type=int, default=90, help="backtest history length")
    p.add_argument("--balance", type=float, default=1000.0, help="paper/backtest starting balance")
    p.add_argument("--poll", type=int, default=None, help="seconds between checks")
    p.add_argument("--i-understand-the-risk", action="store_true", help="required for live mode")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")

    strategy = SmaCrossStrategy(a.fast, a.slow, rsi_max=a.rsi_max)
    risk = RiskConfig(a.trade_fraction, a.max_quote, a.stop_loss, a.take_profit)
    key, secret = os.getenv("BINANCE_API_KEY", ""), os.getenv("BINANCE_API_SECRET", "")

    if a.mode in ("backtest", "paper"):
        # Real market data from the public API; no keys and no orders.
        client = BinanceClient(testnet=False)
        if a.mode == "backtest":
            candles = fetch_history(client, a.symbol.upper(), a.interval, a.days)
            print(f"{len(candles)} candles of {a.symbol.upper()} {a.interval}")
            print(backtest(candles, strategy, risk, a.balance).summary())
            return 0
        trader = Trader(client, a.symbol, a.interval, strategy, risk, paper=True,
                        paper_balance=a.balance, state_file="state_paper.json")
    else:
        if not key or not secret:
            sys.exit("Set BINANCE_API_KEY and BINANCE_API_SECRET (see .env.example).")
        if a.mode == "live" and not a.i_understand_the_risk:
            sys.exit("Live mode places real orders with real money. "
                     "Re-run with --i-understand-the-risk once you have tested on paper and testnet.")
        client = BinanceClient(key, secret, testnet=(a.mode == "testnet"))
        client.sync_time()
        trader = Trader(client, a.symbol, a.interval, strategy, risk, paper=False,
                        state_file=f"state_{a.mode}.json")

    try:
        trader.run(a.poll)
    except KeyboardInterrupt:
        logging.info("Stopped. Open position (if any) is saved and was NOT sold: %s", trader.position)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
