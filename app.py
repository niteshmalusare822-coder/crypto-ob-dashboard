import os

from flask import Flask, Response, jsonify, request

import config as C
import frontend
import scanner

app = Flask(__name__, static_folder=None)

import os
import logging

bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = 1
threads = 4
timeout = 120

logger = logging.getLogger("gunicorn.error")

def post_worker_init(worker):
    import scanner

    logger.info("Starting scanner after Gunicorn worker initialization...")
    scanner.start_background()
    logger.info("Scanner background thread started.")


def _filtered(rows):
    kind = request.args.get("kind", "").upper()
    tf = request.args.get("tf", "").lower()
    status = request.args.get("status", "").upper()
    direction = request.args.get("direction", "").upper()
    out = []
    for r in rows:
        if kind and r["kind"] != kind:
            continue
        if tf and r["timeframe"] != tf:
            continue
        if status and r["status"] != status:
            continue
        if direction and r["direction"] != direction:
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
    return jsonify({
        "status": "ok", "service": "crypto-ob-dashboard",
        "timeframes": C.TIMEFRAMES, "symbols": len(C.SYMBOLS),
        "scans": snap["scans"], "updated_at": snap["updated_at"],
        "scan_seconds": snap["scan_seconds"], "errors": len(snap["errors"]),
    })


@app.get("/api/zones")
def zones():
    snap = scanner.snapshot()
    rows = _filtered(snap["zones"])
    return jsonify({
        "warming": snap["updated_at"] is None,
        "updated_at": snap["updated_at"], "scan_seconds": snap["scan_seconds"],
        "count": len(rows),
        "counts": {
            "active": sum(r["status"] == "ACTIVE" for r in snap["zones"]),
            "ob_fvg": sum(r["status"] == "ACTIVE" and r["kind"] == "OB+FVG" for r in snap["zones"]),
            "near": sum(r["status"] == "ACTIVE" and r["near"] for r in snap["zones"]),
        },
        "results": rows, "errors": snap["errors"],
    })


@app.get("/api/zones/<path:symbol>")
def one_symbol(symbol):
    base = symbol.upper().replace("/USDT", "")
    if base not in C.SYMBOLS:
        return jsonify({"error": "Unsupported symbol"}), 404
    snap = scanner.snapshot()
    rows = [r for r in _filtered(snap["zones"]) if r["symbol"] == base]
    return jsonify({"symbol": base, "count": len(rows), "results": rows,
                    "updated_at": snap["updated_at"]})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
