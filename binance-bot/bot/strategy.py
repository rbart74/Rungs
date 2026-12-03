"""Trading signals. Pure functions of a list of closing prices, so they are easy to test."""
from __future__ import annotations

BUY, SELL, HOLD = "BUY", "SELL", "HOLD"


def sma(values: list[float], n: int) -> float | None:
    if len(values) < n:
        return None
    return sum(values[-n:]) / n


def rsi(values: list[float], n: int = 14) -> float | None:
    """Wilder's RSI."""
    if len(values) <= n:
        return None
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = values[i] - values[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    avg_g, avg_l = gains / n, losses / n
    for i in range(n + 1, len(values)):
        d = values[i] - values[i - 1]
        avg_g = (avg_g * (n - 1) + max(d, 0)) / n
        avg_l = (avg_l * (n - 1) + max(-d, 0)) / n
    if avg_l == 0:
        return 100.0
    return 100 - 100 / (1 + avg_g / avg_l)


class SmaCrossStrategy:
    """Buy when the fast SMA crosses above the slow SMA, sell when it crosses below.

    An optional RSI filter skips buys when the market is already overbought.
    """

    def __init__(self, fast: int = 9, slow: int = 21, rsi_period: int = 14, rsi_max: float = 70):
        if fast >= slow:
            raise ValueError("fast period must be shorter than slow period")
        self.fast, self.slow = fast, slow
        self.rsi_period, self.rsi_max = rsi_period, rsi_max

    @property
    def warmup(self) -> int:
        return max(self.slow, self.rsi_period) + 2

    def signal(self, closes: list[float]) -> str:
        if len(closes) < self.slow + 1:
            return HOLD
        prev, cur = closes[:-1], closes
        f0, s0 = sma(prev, self.fast), sma(prev, self.slow)
        f1, s1 = sma(cur, self.fast), sma(cur, self.slow)
        if f0 <= s0 and f1 > s1:
            r = rsi(closes, self.rsi_period)
            if r is not None and r > self.rsi_max:
                return HOLD
            return BUY
        if f0 >= s0 and f1 < s1:
            return SELL
        return HOLD
