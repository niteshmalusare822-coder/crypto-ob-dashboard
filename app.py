from flask import Flask, jsonify, render_template
from market_data import fetch_ohlcv
from ob_engine import detect_order_blocks
from config import SYMBOLS, TIMEFRAMES, LIMIT

app = Flask(__name__)

@app.get("/")
def index():
    return render_template("index.html", symbols=SYMBOLS, timeframes=TIMEFRAMES)

@app.get("/api/health")
def health():
    return jsonify({"status": "ok", "service": "crypto-ob-dashboard", "timeframes": TIMEFRAMES})

@app.get("/api/ob")
def all_order_blocks():
    results, errors = [], []
    for symbol in SYMBOLS:
        for timeframe in TIMEFRAMES:
            try:
                candles = fetch_ohlcv(symbol, timeframe, LIMIT)
                results.extend(detect_order_blocks(candles, symbol, timeframe))
            except Exception as exc:
                errors.append({"symbol": symbol, "timeframe": timeframe, "error": str(exc)})
    results.sort(key=lambda x: (x["quality_score"], x["timestamp"]), reverse=True)
    return jsonify({"count": len(results), "results": results, "errors": errors})

@app.get("/api/ob/<path:symbol>")
def one_symbol(symbol):
    if symbol not in SYMBOLS:
        return jsonify({"error": "Unsupported symbol"}), 404
    results, errors = [], []
    for timeframe in TIMEFRAMES:
        try:
            results.extend(detect_order_blocks(fetch_ohlcv(symbol, timeframe, LIMIT), symbol, timeframe))
        except Exception as exc:
            errors.append({"timeframe": timeframe, "error": str(exc)})
    return jsonify({"symbol": symbol, "results": results, "errors": errors})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
