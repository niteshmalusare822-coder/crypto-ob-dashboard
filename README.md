# Crypto OB Intelligence Dashboard

Standalone multi-timeframe Order Block candidate monitor for 17 USDT markets.

## Configuration
- Exchange: Binance public OHLCV (no API key required)
- Timeframes: 4h, 1h, 15m
- Symbols: configured in `config.py`
- Refresh: 60 seconds in browser
- No order placement or private exchange credentials

## Run locally
```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```
Open http://127.0.0.1:5000

## API
- `GET /api/health`
- `GET /api/ob`
- `GET /api/ob/BTC/USDT` (URL-encode slash as `%2F` if needed)

## Important limitations
The detector is a transparent candle-based heuristic, not a claim that institutional orders are observable. It marks a candidate as mitigated when price re-enters its zone and invalid when price closes beyond the far edge. These rules need validation and backtesting before any trading use. Exchange symbol availability varies; unsupported markets are returned in the API `errors` array.
