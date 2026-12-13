# Public market-data configuration. No API keys are required for public OHLCV.
EXCHANGE_ID = "binance"
TIMEFRAMES = ["4h", "1h", "15m"]
LIMIT = 300
SYMBOLS = [
    "BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "AVAX/USDT",
    "LINK/USDT", "DOGE/USDT", "ADA/USDT", "DEXE/USDT", "BANK/USDT",
    "BNB/USDT", "SUI/USDT", "HBAR/USDT", "LTC/USDT", "BCH/USDT",
    "DOT/USDT", "1000PEPE/USDT"
]
# OB freshness and quality are analytical heuristics, not proof of institutional orders.
PIVOT_LOOKBACK = 3
DISPLACEMENT_ATR_MULTIPLE = 1.2
MAX_BLOCK_AGE_BARS = 150
