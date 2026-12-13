import ccxt
from config import EXCHANGE_ID

_exchange = None

def get_exchange():
    global _exchange
    if _exchange is None:
        klass = getattr(ccxt, EXCHANGE_ID)
        _exchange = klass({"enableRateLimit": True, "timeout": 15000})
    return _exchange

def fetch_ohlcv(symbol, timeframe, limit):
    exchange = get_exchange()
    markets = exchange.load_markets()
    if symbol not in markets:
        raise ValueError(f"{symbol} is not listed on {EXCHANGE_ID}")
    rows = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
    return [
        {"timestamp": r[0], "open": float(r[1]), "high": float(r[2]),
         "low": float(r[3]), "close": float(r[4]), "volume": float(r[5])}
        for r in rows
    ]
