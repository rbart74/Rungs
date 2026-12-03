"""Minimal Binance Spot REST client (HMAC-SHA256 signed endpoints).

Only the endpoints the bot needs are implemented. Docs:
https://developers.binance.com/docs/binance-spot-api-docs/rest-api
"""
from __future__ import annotations

import hashlib
import hmac
import time
from decimal import Decimal, ROUND_DOWN
from urllib.parse import urlencode

import requests

LIVE_URL = "https://api.binance.com"
TESTNET_URL = "https://testnet.binance.vision"


class BinanceError(RuntimeError):
    pass


class BinanceClient:
    def __init__(self, api_key: str = "", api_secret: str = "", testnet: bool = True,
                 timeout: float = 10.0, recv_window: int = 5000):
        self.api_key = api_key
        self.api_secret = api_secret.encode()
        self.base_url = TESTNET_URL if testnet else LIVE_URL
        self.timeout = timeout
        self.recv_window = recv_window
        self.session = requests.Session()
        if api_key:
            self.session.headers["X-MBX-APIKEY"] = api_key
        self._time_offset_ms = 0

    # ---- low level -------------------------------------------------------
    def _request(self, method: str, path: str, params: dict | None = None, signed: bool = False):
        params = {k: v for k, v in (params or {}).items() if v is not None}
        if signed:
            if not self.api_secret:
                raise BinanceError("API key/secret required for signed endpoint " + path)
            params["timestamp"] = int(time.time() * 1000) + self._time_offset_ms
            params["recvWindow"] = self.recv_window
            query = urlencode(params)
            sig = hmac.new(self.api_secret, query.encode(), hashlib.sha256).hexdigest()
            query += "&signature=" + sig
        else:
            query = urlencode(params)
        url = f"{self.base_url}{path}" + (f"?{query}" if query else "")
        resp = self.session.request(method, url, timeout=self.timeout)
        try:
            data = resp.json()
        except ValueError:
            resp.raise_for_status()
            raise
        if resp.status_code >= 400:
            raise BinanceError(f"{resp.status_code} {data}")
        return data

    def sync_time(self) -> None:
        server = self._request("GET", "/api/v3/time")["serverTime"]
        self._time_offset_ms = server - int(time.time() * 1000)

    # ---- market data -----------------------------------------------------
    def klines(self, symbol: str, interval: str, limit: int = 500,
               start_time: int | None = None, end_time: int | None = None) -> list[dict]:
        raw = self._request("GET", "/api/v3/klines", {
            "symbol": symbol, "interval": interval, "limit": limit,
            "startTime": start_time, "endTime": end_time,
        })
        return [{
            "open_time": k[0], "open": float(k[1]), "high": float(k[2]),
            "low": float(k[3]), "close": float(k[4]), "volume": float(k[5]),
            "close_time": k[6],
        } for k in raw]

    def price(self, symbol: str) -> float:
        return float(self._request("GET", "/api/v3/ticker/price", {"symbol": symbol})["price"])

    def symbol_filters(self, symbol: str) -> "SymbolFilters":
        info = self._request("GET", "/api/v3/exchangeInfo", {"symbol": symbol})
        return SymbolFilters.from_exchange_info(info["symbols"][0])

    # ---- account / trading ----------------------------------------------
    def balances(self) -> dict[str, float]:
        acct = self._request("GET", "/api/v3/account", signed=True)
        return {b["asset"]: float(b["free"]) for b in acct["balances"]
                if float(b["free"]) > 0 or float(b["locked"]) > 0}

    def market_order(self, symbol: str, side: str, quantity: str | None = None,
                     quote_qty: str | None = None) -> dict:
        if (quantity is None) == (quote_qty is None):
            raise ValueError("pass exactly one of quantity or quote_qty")
        return self._request("POST", "/api/v3/order", {
            "symbol": symbol, "side": side, "type": "MARKET",
            "quantity": quantity, "quoteOrderQty": quote_qty,
            "newOrderRespType": "FULL",
        }, signed=True)


class SymbolFilters:
    """Exchange rules for a symbol: quantity step, min qty, min notional."""

    def __init__(self, base: str, quote: str, step_size: str, min_qty: str, min_notional: str):
        self.base = base
        self.quote = quote
        self.step_size = Decimal(step_size)
        self.min_qty = Decimal(min_qty)
        self.min_notional = Decimal(min_notional)

    @classmethod
    def from_exchange_info(cls, s: dict) -> "SymbolFilters":
        f = {x["filterType"]: x for x in s["filters"]}
        lot = f.get("LOT_SIZE", {"stepSize": "0.00000001", "minQty": "0"})
        notional = f.get("NOTIONAL") or f.get("MIN_NOTIONAL") or {"minNotional": "0"}
        return cls(s["baseAsset"], s["quoteAsset"], lot["stepSize"], lot["minQty"],
                   notional["minNotional"])

    def round_qty(self, qty: float) -> Decimal:
        q = Decimal(str(qty))
        if self.step_size > 0:
            q = (q / self.step_size).to_integral_value(rounding=ROUND_DOWN) * self.step_size
        return q.normalize() if q != 0 else Decimal(0)

    def is_tradeable(self, qty: Decimal, price: float) -> bool:
        return qty >= self.min_qty and qty > 0 and qty * Decimal(str(price)) >= self.min_notional
