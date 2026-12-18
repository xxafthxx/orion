"""Public order books and funding history from eight exchanges. No keys, no accounts, read-only.

CCXT covers the same ground for 100+ venues and is the adapter to move to when breadth is needed. It is not used
here because installing it changes shared packages in ORION's own Python environment (urllib3, requests, idna):
see enterprise/README.md.
"""
from __future__ import annotations

from .. import guard

Book = tuple[list[tuple[float, float]], list[tuple[float, float]]]     # (bids, asks), best first

KRAKEN_BASE = {"BTC": "XBT", "DOGE": "XDG"}


def _levels(raw) -> list[tuple[float, float]]:
    return [(float(x[0]), float(x[1])) for x in raw if float(x[1]) > 0]


def _binance(b, q):
    j = guard.get("https://api.binance.com/api/v3/depth", {"symbol": b + q, "limit": 100}, counted=False).json()
    return _levels(j["bids"]), _levels(j["asks"])


def _kraken(b, q):
    j = guard.get("https://api.kraken.com/0/public/Depth", {"pair": KRAKEN_BASE.get(b, b) + q, "count": 100},
                  counted=False).json()
    if j.get("error"):
        raise LookupError(str(j["error"]))
    book = next(iter(j["result"].values()))
    return _levels(book["bids"]), _levels(book["asks"])


def _coinbase(b, q):
    j = guard.get(f"https://api.exchange.coinbase.com/products/{b}-{q}/book", {"level": 2}, counted=False).json()
    if "bids" not in j:
        raise LookupError(j.get("message", "no book"))
    return _levels(j["bids"][:100]), _levels(j["asks"][:100])


def _okx(b, q):
    j = guard.get("https://www.okx.com/api/v5/market/books", {"instId": f"{b}-{q}", "sz": 100}, counted=False).json()
    if j.get("code") != "0" or not j.get("data"):
        raise LookupError(j.get("msg", "no book"))
    return _levels(j["data"][0]["bids"]), _levels(j["data"][0]["asks"])


def _bybit(b, q):
    j = guard.get("https://api.bybit.com/v5/market/orderbook", {"category": "spot", "symbol": b + q, "limit": 100},
                  counted=False).json()
    if j.get("retCode") != 0:
        raise LookupError(j.get("retMsg", "no book"))
    return _levels(j["result"]["b"]), _levels(j["result"]["a"])


def _kucoin(b, q):
    j = guard.get("https://api.kucoin.com/api/v1/market/orderbook/level2_100", {"symbol": f"{b}-{q}"},
                  counted=False).json()
    if j.get("code") != "200000" or not j.get("data") or not j["data"].get("bids"):
        raise LookupError(j.get("msg", "no book"))
    return _levels(j["data"]["bids"]), _levels(j["data"]["asks"])


def _bitstamp(b, q):
    r = guard.get(f"https://www.bitstamp.net/api/v2/order_book/{(b + q).lower()}/", counted=False)
    if r.status_code != 200:
        raise LookupError(f"HTTP {r.status_code}")
    j = r.json()
    return _levels(j["bids"][:100]), _levels(j["asks"][:100])


def _gate(b, q):
    j = guard.get("https://api.gateio.ws/api/v4/spot/order_book", {"currency_pair": f"{b}_{q}", "limit": 100},
                  counted=False).json()
    if "bids" not in j:
        raise LookupError(j.get("message", "no book"))
    return _levels(j["bids"]), _levels(j["asks"])


VENUES = {"binance": _binance, "kraken": _kraken, "coinbase": _coinbase, "okx": _okx, "bybit": _bybit,
          "kucoin": _kucoin, "bitstamp": _bitstamp, "gate": _gate}


def book(venue: str, base: str, quote: str) -> Book:
    """Top of one venue's book. Raises LookupError when the venue does not list the pair."""
    bids, asks = VENUES[venue](base, quote)
    if not bids or not asks or bids[0][0] >= asks[0][0] * 1.05:
        raise LookupError("empty or crossed book")
    return bids, asks


def vwap(levels: list[tuple[float, float]], usd: float) -> float | None:
    """Average price paid (asks) or received (bids) to trade `usd` worth; None when the book shown is too thin."""
    left, qty = usd, 0.0
    for px, q in levels:
        take = min(left, px * q)
        qty += take / px
        left -= take
        if left <= 1e-9:
            return usd / qty
    return None


def funding_history(venue: str, base: str, days: int = 730) -> list[tuple[int, float]]:
    """[(time in ms, funding rate for that period)] oldest first, for the USDT perpetual. Binance, Bybit, OKX."""
    import time
    end = int(time.time() * 1000)
    start = end - days * 86_400_000
    out: dict[int, float] = {}
    if venue == "binance":
        cur = start
        while cur < end:
            j = guard.get("https://fapi.binance.com/fapi/v1/fundingRate",
                          {"symbol": base + "USDT", "startTime": cur, "limit": 1000}, counted=False).json()
            if not isinstance(j, list) or not j:
                break
            for x in j:
                out[int(x["fundingTime"])] = float(x["fundingRate"])
            if len(j) < 1000:
                break
            cur = int(j[-1]["fundingTime"]) + 1
    elif venue == "bybit":
        cur = end
        while cur > start:
            j = guard.get("https://api.bybit.com/v5/market/funding/history",
                          {"category": "linear", "symbol": base + "USDT", "endTime": cur, "limit": 200},
                          counted=False).json()
            lst = (j.get("result") or {}).get("list") or []
            if not lst:
                break
            for x in lst:
                out[int(x["fundingRateTimestamp"])] = float(x["fundingRate"])
            oldest = min(int(x["fundingRateTimestamp"]) for x in lst)
            if oldest >= cur or len(lst) < 200:
                break
            cur = oldest - 1
    elif venue == "okx":                      # OKX keeps roughly three months
        after = ""
        for _ in range(12):
            p = {"instId": f"{base}-USDT-SWAP", "limit": 100}
            if after:
                p["after"] = after
            lst = guard.get("https://www.okx.com/api/v5/public/funding-rate-history", p, counted=False).json().get("data") or []
            if not lst:
                break
            for x in lst:
                out[int(x["fundingTime"])] = float(x.get("realizedRate") or x["fundingRate"])
            after = lst[-1]["fundingTime"]
            if int(after) < start:
                break
    else:
        raise ValueError(venue)
    return sorted((t, r) for t, r in out.items() if t >= start)
