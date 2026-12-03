"""Replay historical candles through the same strategy and risk rules."""
from __future__ import annotations

from dataclasses import dataclass, field

from .strategy import BUY, SELL, SmaCrossStrategy
from .trader import PaperBroker, Position, RiskConfig, exit_reason


@dataclass
class BacktestResult:
    start_equity: float
    end_equity: float
    trades: list[dict] = field(default_factory=list)
    max_drawdown_pct: float = 0.0
    buy_and_hold_pct: float = 0.0

    @property
    def return_pct(self) -> float:
        return (self.end_equity / self.start_equity - 1) * 100

    @property
    def win_rate(self) -> float:
        closed = [t for t in self.trades if "pnl_pct" in t]
        return 100 * sum(t["pnl_pct"] > 0 for t in closed) / len(closed) if closed else 0.0

    def summary(self) -> str:
        n = len([t for t in self.trades if "pnl_pct" in t])
        return (f"Return: {self.return_pct:+.2f}%  (buy & hold {self.buy_and_hold_pct:+.2f}%)\n"
                f"Equity: {self.start_equity:.2f} -> {self.end_equity:.2f}\n"
                f"Closed trades: {n}  win rate: {self.win_rate:.1f}%\n"
                f"Max drawdown: {self.max_drawdown_pct:.2f}%")


def backtest(candles: list[dict], strategy: SmaCrossStrategy, risk: RiskConfig,
             start_balance: float = 1000.0, fee: float = 0.001) -> BacktestResult:
    broker = PaperBroker(start_balance, fee)
    pos = Position()
    res = BacktestResult(start_balance, start_balance)
    closes: list[float] = []
    peak = start_balance

    for c in candles:
        # Stops are checked against the candle's range before the close-based signal.
        if pos.open:
            low_reason = exit_reason(pos, c["low"], risk)
            high_reason = exit_reason(pos, c["high"], risk)
            if low_reason == "stop-loss":  # assume the worse outcome if both hit
                price = pos.entry_price * (1 - risk.stop_loss_pct)
                reason = low_reason
            elif high_reason == "take-profit":
                price = pos.entry_price * (1 + risk.take_profit_pct)
                reason = high_reason
            else:
                reason = None
            if reason:
                broker.sell(pos.qty, price)
                res.trades.append(_close(pos, price, reason, c))
                pos = Position()

        closes.append(c["close"])
        sig = strategy.signal(closes)
        if sig == BUY and not pos.open:
            spend = min(broker.quote * risk.trade_fraction, risk.max_quote_per_trade)
            if spend > 0:
                qty, _ = broker.buy(spend, c["close"])
                pos = Position(qty, c["close"])
                res.trades.append({"time": c["open_time"], "side": "BUY", "price": c["close"]})
        elif sig == SELL and pos.open:
            broker.sell(pos.qty, c["close"])
            res.trades.append(_close(pos, c["close"], "signal", c))
            pos = Position()

        equity = broker.quote + broker.base * c["close"]
        peak = max(peak, equity)
        res.max_drawdown_pct = max(res.max_drawdown_pct, (peak - equity) / peak * 100)

    if candles:
        res.end_equity = broker.quote + broker.base * candles[-1]["close"]
        res.buy_and_hold_pct = (candles[-1]["close"] / candles[0]["close"] - 1) * 100
    return res


def _close(pos: Position, price: float, reason: str, c: dict) -> dict:
    return {"time": c["open_time"], "side": "SELL", "price": price, "reason": reason,
            "pnl_pct": (price / pos.entry_price - 1) * 100}
