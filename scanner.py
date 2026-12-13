"""scanner.py — fetch candles, detect zones, keep the result in memory.

The browser never waits for the exchange. A background thread rescans every
REFRESH_SECONDS and /api/zones returns the last finished scan immediately.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import config as C
import data as D
import zones as Z

VENUES = ["coindcx"] + list(D.FAILOVER)
MIN_BARS = {"1h": 100, "15m": 100}

_lock = threading.Lock()
_state = {
    "zones": [], "errors": [], "updated_at": None, "scan_seconds": None,
    "scans": 0, "sources": {}, "started": False,
}


def fetch_closed(symbol, timeframe):
    """Closed candles for one symbol/timeframe, trying each venue in turn."""
    last_error = "no data"
    for venue in VENUES:
        try:
            df, meta = D.fetch_ohlcv_history(venue, symbol, timeframe, C.BARS[timeframe])
        except Exception as exc:                      # a venue may be down or blocked
            last_error = f"{venue}: {type(exc).__name__}"
            continue
        if df is None or len(df) < MIN_BARS.get(timeframe, 100):
            last_error = f"{venue}: {(meta or {}).get('error', 'too few bars')}"
            continue
        df, _ = D.drop_forming(df, timeframe)
        return df, venue
    raise RuntimeError(last_error)


def scan_one(job):
    symbol, timeframe = job
    df, venue = fetch_closed(symbol, timeframe)
    found = Z.detect_zones(df, symbol, timeframe, C.PARAMS,
                           keep_inactive=C.KEEP_INACTIVE, near_pct=C.NEAR_PCT)
    for row in found:
        row["source"] = venue
    return job, found, venue


def scan_all():
    started = time.time()
    jobs = [(s, tf) for s in C.SYMBOLS for tf in C.TIMEFRAMES]
    zones, errors, sources = [], [], {}
    with ThreadPoolExecutor(max_workers=C.FETCH_WORKERS) as pool:
        futures = [(job, pool.submit(scan_one, job)) for job in jobs]
        for job, fut in futures:
            try:
                _, found, venue = fut.result()
                zones.extend(found)
                sources[f"{job[0]}/{job[1]}"] = venue
            except Exception as exc:
                errors.append({"symbol": job[0], "timeframe": job[1],
                               "error": str(exc)[:200]})
    with _lock:
        _state.update({
            "zones": zones, "errors": errors, "sources": sources,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "scan_seconds": round(time.time() - started, 1),
            "scans": _state["scans"] + 1,
        })


def _loop():
    while True:
        try:
            scan_all()
        except Exception as exc:                      # never let the thread die
            with _lock:
                _state["errors"] = [{"error": f"scan failed: {exc}"[:200]}]
        time.sleep(C.REFRESH_SECONDS)


def start_background():
    with _lock:
        if _state["started"]:
            return
        _state["started"] = True
    threading.Thread(target=_loop, name="zone-scanner", daemon=True).start()


def snapshot():
    with _lock:
        return {k: (list(v) if isinstance(v, list) else v) for k, v in _state.items()}
