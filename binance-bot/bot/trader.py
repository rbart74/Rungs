"""Position management and the live/paper trading loop."""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass

from .client import BinanceClient, SymbolFilters
from .strategy import BUY, SELL, SmaCrossStrategy

log = logging.getLogger("bot")

INTERVAL_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800,
                    "1h": 3600, "2h": 7200, "4h": 14400, "1d": 86400}


@dataclass
class Position:
    qty: float = 0.0
    entry_price: float = 0.0

    @property
    def open(self) -> bool:
        return self.qty > 0


@dataclass
class RiskConfig:
    trade_fraction: float = 0.10   # share of free quote balance spent per buy
    max_quote_per_trade: float = 100.0
    stop_loss_pct: float = 0.03    # exit if price falls 3% below entry
    take_profit_pct: float = 0.06  # exit if price rises 6% above entry


def exit_reason(pos: Position, price: float, risk: RiskConfig) -> str | None:
    if not pos.open:
        return None
    if price <= pos.entry_price * (1 - risk.stop_loss_pct):
        return "stop-loss"
    if price >= pos.entry_price * (1 + risk.take_profit_pct):
        return "take-profit"
    return None


class PaperBroker:
    """Simulated fills at the given price, with a taker fee."""

    def __init__(self, quote_balance: float, fee: float = 0.001):
        self.quote = quote_balance
        self.base = 0.0
        self.fee = fee

    def buy(self, quote_amount: float, price: float) -> tuple[float, float]:
        quote_amount = min(quote_amount, self.quote)
        qty = quote_amount / price * (1 - self.fee)
        self.quote -= quote_amount
        self.base += qty
        return qty, price

    def sell(self, qty: float, price: float) -> tuple[float, float]:
        qty = min(qty, self.base)
        self.base -= qty
        self.quote += qty * price * (1 - self.fee)
        return qty, price


class Trader:
    def __init__(self, client: BinanceClient, symbol: str, interval: str,
                 strategy: SmaCrossStrategy, risk: RiskConfig, paper: bool = True,
                 paper_balance: float = 1000.0, state_file: str = "bot_state.json"):
        self.client = client
        self.symbol = symbol.upper()
        self.interval = interval
        self.strategy = strategy
        self.risk = risk
        self.paper = PaperBroker(paper_balance) if paper else None
        self.state_file = state_file
        self.filters: SymbolFilters = client.symbol_filters(self.symbol)
        self.position = self._load_state()

    # ---- state persistence (so a restart remembers an open position) -----
    def _load_state(self) -> Position:
        try:
            with open(self.state_file) as f:
                data = json.load(f)
            if data.get("symbol") == self.symbol and data.get("paper") == bool(self.paper):
                pos = Position(**data["position"])
                if self.paper and pos.open:
                    self.paper.base = pos.qty
                log.info("Restored position %s", pos)
                return pos
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            pass
        return Position()

    def _save_state(self) -> None:
        tmp = self.state_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"symbol": self.symbol, "paper": bool(self.paper),
                       "position": asdict(self.position)}, f)
        os.replace(tmp, self.state_file)

    # ---- order helpers ---------------------------------------------------
    def _quote_free(self) -> float:
        if self.paper:
            return self.paper.quote
        return self.client.balances().get(self.filters.quote, 0.0)

    def buy(self, price: float) -> None:
        spend = min(self._quote_free() * self.risk.trade_fraction, self.risk.max_quote_per_trade)
        if spend < float(self.filters.min_notional) or spend <= 0:
            log.warning("Buy skipped: spend %.2f below min notional %s", spend, self.filters.min_notional)
            return
        if self.paper:
            qty, fill = self.paper.buy(spend, price)
        else:
            order = self.client.market_order(self.symbol, "BUY", quote_qty=f"{spend:.2f}")
            qty, fill = _fill_summary(order, self.filters.base)
        self.position = Position(qty=qty, entry_price=fill)
        self._save_state()
        log.info("BUY %.8f %s @ %.4f (spent %.2f %s)", qty, self.filters.base, fill, spend, self.filters.quote)

    def sell(self, price: float, reason: str) -> None:
        qty = self.filters.round_qty(self.position.qty)
        if not self.filters.is_tradeable(qty, price):
            log.warning("Sell skipped: qty %s below exchange minimums", qty)
            return
        if self.paper:
            sold, fill = self.paper.sell(float(qty), price)
        else:
            order = self.client.market_order(self.symbol, "SELL", quantity=str(qty))
            sold, fill = _fill_summary(order)
        pnl = (fill - self.position.entry_price) / self.position.entry_price * 100
        log.info("SELL %.8f @ %.4f (%s, %+.2f%%)", sold, fill, reason, pnl)
        self.position = Position()
        self._save_state()

    # ---- main loop -------------------------------------------------------
    def step(self) -> None:
        candles = self.client.klines(self.symbol, self.interval, limit=self.strategy.warmup + 50)
        closed = candles[:-1]  # last candle is still forming
        closes = [c["close"] for c in closed]
        price = self.client.price(self.symbol)

        reason = exit_reason(self.position, price, self.risk)
        if reason:
            self.sell(price, reason)
            return

        sig = self.strategy.signal(closes)
        if sig == BUY and not self.position.open:
            self.buy(price)
        elif sig == SELL and self.position.open:
            self.sell(price, "signal")
        else:
            log.debug("%s price=%.4f signal=%s position=%s", self.symbol, price, sig, self.position)

        if self.paper:
            equity = self.paper.quote + self.paper.base * price
            log.info("Paper equity: %.2f %s", equity, self.filters.quote)

    def run(self, poll_seconds: int | None = None) -> None:
        poll = poll_seconds or min(INTERVAL_SECONDS.get(self.interval, 60), 60)
        log.info("Trading %s on %s (%s mode). Ctrl+C to stop.", self.symbol, self.interval,
                 "PAPER" if self.paper else "REAL ORDERS on " + self.client.base_url)
        while True:
            try:
                self.step()
            except KeyboardInterrupt:
                raise
            except Exception:  # keep running through transient API/network errors
                log.exception("Step failed; retrying next cycle")
            time.sleep(poll)


def _fill_summary(order: dict, fee_asset: str | None = None) -> tuple[float, float]:
    """Return (net executed qty, average fill price) from a FULL order response."""
    qty = float(order["executedQty"])
    quote = float(order["cummulativeQuoteQty"])
    avg = quote / qty if qty else 0.0
    if fee_asset:  # commission charged in the base asset reduces what we hold
        qty -= sum(float(f["commission"]) for f in order.get("fills", [])
                   if f.get("commissionAsset") == fee_asset)
    return qty, avg
