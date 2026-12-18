---

#### 4. `scanner.py`
```python
"""Closed-candle multi-timeframe zone scan and linked 5M signal pipeline."""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import config as C
import data as D
import zones as Z
import targets as T

logger = logging.getLogger("crypto-ob-scanner")

VENUES = ["coindcx"] + list(D.FAILOVER)
MIN_BARS = {"1h": 100, "15m": 100, "5m": 100}

_lock = threading.Lock()
_state = {
    "zones": [],
    "signals": [],
    "errors": [],
    "updated_at": None,
    "scan_seconds": None,
    "scans": 0,
    "sources": {},
    "started": False,
}


def fetch_closed(symbol, timeframe):
    """Closed candles only; fail over across configured venues."""
    last_error = "no data"
    for venue in VENUES:
        try:
            df, meta = D.fetch_ohlcv_history(
                venue, symbol, timeframe, C.BARS[timeframe])
        except Exception as exc:
            last_error = f"{venue}: {type(exc).__name__}: {str(exc)[:120]}"
            continue
        if df is None or len(df) < MIN_BARS.get(timeframe, 100):
            last_error = f"{venue}: {(meta or {}).get('error', 'too few bars')}"
            continue
        df, _ = D.drop_forming(df, timeframe)
        if df is None or len(df) < MIN_BARS.get(timeframe, 100):
            last_error = f"{venue}: too few closed bars"
            continue
        return df, venue
    raise RuntimeError(last_error)


def scan_one(job):
    symbol, timeframe = job
    df, venue = fetch_closed(symbol, timeframe)
    found = Z.detect_zones(
        df, symbol, timeframe, C.PARAMS,
        keep_inactive=C.KEEP_INACTIVE, near_pct=C.NEAR_PCT)
    for row in found:
        row["source"] = venue
    return job, found, venue, df


def _deduplicate_zones(zones):
    """Remove duplicate zones across scans while preserving order."""
    seen = set()
    unique = []
    for z in zones:
        key = (
            z.get("symbol"),
            z.get("timeframe"),
            z.get("kind"),
            z.get("direction"),
            z.get("formed_at"),
            z.get("confirmed_at"),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(z)
    return unique


def scan_all():
    started = time.time()
    jobs = [(s, tf) for s in C.SYMBOLS for tf in C.TIMEFRAMES]
    zones, errors, sources, frames = [], [], {}, {}

    with ThreadPoolExecutor(max_workers=C.FETCH_WORKERS) as pool:
        futures = [(job, pool.submit(scan_one, job)) for job in jobs]
        for job, fut in futures:
            symbol, timeframe = job
            try:
                _, found, venue, df = fut.result()
                zones.extend(found)
                sources[f"{symbol}/{timeframe}"] = venue
                frames[(symbol, timeframe)] = df
            except Exception as exc:
                err_msg = f"{type(exc).__name__}: {str(exc)}"[:200]
                logger.error("Scan failed [%s][%s]: %s", symbol, timeframe, err_msg)
                errors.append({
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "error": err_msg,
                })

    zones = _deduplicate_zones(zones)

    # Attach causal 1H bias + 15M OB/FVG setup + linked 5M CHoCH/MSS & retest confirmation.
    try:
        zones = T.attach_trade_plans(zones, C.TRADE_CONFIG, frames=frames)
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {str(exc)}"[:200]
        logger.error("Trade plan attachment failed: %s", err_msg)
        errors.append({"stage": "trade_plans", "error": err_msg})

    try:
        signals = T.build_symbol_summaries(zones, symbols=C.SYMBOLS, frames=frames)
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {str(exc)}"[:200]
        logger.error("Symbol summary build failed: %s", err_msg)
        errors.append({"stage": "symbol_summaries", "error": err_msg})
        signals = []

    # Release raw candle frames once confirmation evaluation finishes.
    frames.clear()

    with _lock:
        _state.update({
            "zones": zones,
            "signals": signals,
            "errors": errors,
            "sources": sources,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "scan_seconds": round(time.time() - started, 1),
            "scans": _state["scans"] + 1,
        })


def _loop():
    while True:
        try:
            scan_all()
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {str(exc)}"[:200]
            logger.exception("Unhandled scanner loop error: %s", err_msg)
            with _lock:
                _state["errors"] = [{"stage": "scan", "error": err_msg}]
        time.sleep(C.REFRESH_SECONDS)


def start_background():
    with _lock:
        if _state["started"]:
            return
        _state["started"] = True
    threading.Thread(target=_loop, name="zone-scanner", daemon=True).start()


def snapshot():
    with _lock:
        return {k: (list(v) if isinstance(v, list) else v)
                for k, v in _state.items()}
