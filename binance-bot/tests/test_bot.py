import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from bot.backtest import backtest
from bot.client import BinanceClient, SymbolFilters
from bot.strategy import BUY, HOLD, SELL, SmaCrossStrategy, rsi, sma
from bot.trader import Position, RiskConfig, Trader, _fill_summary, exit_reason


def test_sma_and_rsi():
    assert sma([1, 2, 3, 4], 2) == 3.5
    assert sma([1], 2) is None
    assert rsi(list(range(1, 30))) == 100.0
    assert rsi(list(range(30, 1, -1))) < 1


def test_crossover_signals():
    s = SmaCrossStrategy(fast=2, slow=4, rsi_max=101)
    assert s.signal([10, 10, 10, 10, 10]) == HOLD
    assert s.signal([10, 10, 10, 10, 9, 13]) == BUY
    assert s.signal([10, 10, 10, 10, 11, 7]) == SELL


def test_rsi_filter_blocks_overbought_buy():
    s = SmaCrossStrategy(fast=2, slow=4, rsi_period=3, rsi_max=50)
    assert s.signal([10, 10, 10, 10, 9, 13]) == HOLD


def test_exit_reason():
    r = RiskConfig(stop_loss_pct=0.05, take_profit_pct=0.10)
    p = Position(1, 100)
    assert exit_reason(p, 94, r) == "stop-loss"
    assert exit_reason(p, 111, r) == "take-profit"
    assert exit_reason(p, 100, r) is None
    assert exit_reason(Position(), 1, r) is None


def test_filters_round_down_to_step():
    f = SymbolFilters("BTC", "USDT", "0.00001000", "0.00001", "5")
    assert str(f.round_qty(0.123456789)) == "0.12345"
    assert f.is_tradeable(f.round_qty(0.001), 10_000)       # 10 USDT
    assert not f.is_tradeable(f.round_qty(0.0001), 10_000)  # 1 USDT < min notional


def test_fill_summary_subtracts_base_commission():
    order = {"executedQty": "1.0", "cummulativeQuoteQty": "100",
             "fills": [{"commission": "0.001", "commissionAsset": "BTC"}]}
    qty, avg = _fill_summary(order, "BTC")
    assert math.isclose(qty, 0.999) and avg == 100


def _candles(prices):
    return [{"open_time": i, "open": p, "high": p, "low": p, "close": p, "volume": 1}
            for i, p in enumerate(prices)]


def test_backtest_profits_on_trend_then_exits():
    prices = [100] * 30 + [100 + i for i in range(1, 30)] + [130 - i for i in range(1, 30)]
    r = backtest(_candles(prices), SmaCrossStrategy(3, 8, rsi_max=101),
                 RiskConfig(trade_fraction=1, max_quote_per_trade=1e9,
                            stop_loss_pct=0.5, take_profit_pct=0.05))
    sells = [t for t in r.trades if t["side"] == "SELL"]
    assert sells and sells[0]["reason"] == "take-profit"
    assert r.end_equity > r.start_equity


class FakeClient(BinanceClient):
    def __init__(self, prices):
        super().__init__(testnet=True)
        self.prices = prices
        self.i = 0

    def symbol_filters(self, symbol):
        return SymbolFilters("BTC", "USDT", "0.00001", "0.00001", "5")

    def klines(self, symbol, interval, limit=500, **kw):
        window = self.prices[: self.i + 1] + [self.prices[self.i]]  # + forming candle
        return _candles(window)[-limit:]

    def price(self, symbol):
        return self.prices[self.i]


def test_paper_trader_round_trip(tmp_path):
    prices = [100] * 25 + [101, 103, 106, 110, 115, 112, 105, 98, 92]
    client = FakeClient(prices)
    t = Trader(client, "BTCUSDT", "1m", SmaCrossStrategy(2, 5, rsi_max=101),
               RiskConfig(trade_fraction=0.5, max_quote_per_trade=1000,
                          stop_loss_pct=0.5, take_profit_pct=0.5),
               paper=True, paper_balance=1000, state_file=str(tmp_path / "s.json"))
    bought = sold = False
    for i in range(len(prices)):
        client.i = i
        before = t.position.open
        t.step()
        bought |= not before and t.position.open
        sold |= before and not t.position.open
    assert bought and sold

    # state survives a restart
    client.i = 25
    t.step()
    t2 = Trader(client, "BTCUSDT", "1m", t.strategy, t.risk, paper=True,
                state_file=str(tmp_path / "s.json"))
    assert t2.position == t.position
