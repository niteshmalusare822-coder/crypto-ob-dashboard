import os
import logging
from flask import Flask, Response, jsonify, request

import config as C
import frontend
import scanner

app = Flask(__name__, static_folder=None)

bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = 1
threads = 4
timeout = 120

logger = logging.getLogger("gunicorn.error")


def post_worker_init(worker):
    logger.info("Starting scanner after Gunicorn worker initialization...")
    scanner.start_background()
    logger.info("Scanner background thread started.")


def _json_safe(value):
    """Convert NumPy/Pandas scalars and nested containers to stdlib JSON types."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "item"):
        try:
            return _json_safe(value.item())
        except (ValueError, TypeError):
            pass
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except (ValueError, TypeError):
            pass
    return str(value)


def _filtered(rows):
    kind = request.args.get("kind", "").upper()
    tf = request.args.get("tf", "").lower()
    status = request.args.get("status", "").upper()
    direction = request.args.get("direction", "").upper()
    signal = request.args.get("signal", "").upper()
    out = []
    for r in rows:
        if kind and r.get("kind") != kind:
            continue
        if tf and r.get("timeframe") != tf:
            continue
        if status and r.get("status") != status:
            continue
        if direction and r.get("direction") != direction:
            continue
        if signal and r.get("signal", "").upper() != signal:
            continue
        out.append(r)
    return out


@app.get("/")
def index():
    return Response(frontend.render_index(len(C.SYMBOLS), C.TIMEFRAMES),
                    mimetype="text/html")


@app.get("/static/app.js")
def app_js():
    return Response(frontend.APP_JS, mimetype="application/javascript")


@app.get("/static/style.css")
def style_css():
    return Response(frontend.STYLE_CSS, mimetype="text/css")


@app.get("/api/health")
def health():
    snap = scanner.snapshot()
    signals = snap.get("signals", [])
    return jsonify(_json_safe({
        "status": "ok",
        "service": "crypto-ob-dashboard",
        "timeframes": C.TIMEFRAMES,
        "symbols": len(C.SYMBOLS),
        "scans": snap["scans"],
        "updated_at": snap["updated_at"],
        "scan_seconds": snap["scan_seconds"],
        "errors": len(snap["errors"]),
        "signal_counts": {
            "buy": sum(s.get("signal") == "BUY" for s in signals),
            "sell": sum(s.get("signal") == "SELL" for s in signals),
            "wait": sum(s.get("signal") == "WAIT" for s in signals),
        },
    }))


@app.get("/api/zones")
def zones():
    snap = scanner.snapshot()
    all_rows = snap.get("zones", [])
    signals = snap.get("signals", [])
    rows = _filtered(all_rows)
    return jsonify(_json_safe({
        "warming": snap["updated_at"] is None,
        "updated_at": snap["updated_at"],
        "scan_seconds": snap["scan_seconds"],
        "count": len(rows),
        "counts": {
            "active": sum(r.get("status") == "ACTIVE" for r in all_rows),
            "ob_fvg": sum(r.get("status") == "ACTIVE" and r.get("kind") == "OB+FVG" for r in all_rows),
            "near": sum(r.get("status") == "ACTIVE" and bool(r.get("near")) for r in all_rows),
            "buy": sum(s.get("signal") == "BUY" for s in signals),
            "sell": sum(s.get("signal") == "SELL" for s in signals),
            "wait": sum(s.get("signal") == "WAIT" for s in signals),
        },
        "signals": signals,
        "results": rows,
        "errors": snap["errors"],
    }))


@app.get("/api/zones/<path:symbol>")
def one_symbol(symbol):
    base = symbol.upper().replace("/USDT", "")
    if base not in C.SYMBOLS:
        return jsonify({"error": "Unsupported symbol"}), 404
    snap = scanner.snapshot()
    rows = [r for r in _filtered(snap.get("zones", [])) if r.get("symbol") == base]
    sym_signal = next((s for s in snap.get("signals", []) if s.get("symbol") == base), None)
    return jsonify(_json_safe({
        "symbol": base,
        "count": len(rows),
        "signal_summary": sym_signal,
        "results": rows,
        "updated_at": snap["updated_at"],
    }))


if __name__ == "__main__":
    scanner.start_background()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
