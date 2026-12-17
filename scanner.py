"""scanner.py — closed-candle multi-timeframe zone scan and 5M trade plans."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import config as C
import data as D
import zones as Z
import targets as T

VENUES = ["coindcx"] + list(D.FAILOVER)
MIN_BARS = {"1h": 100, "15m": 100, "5m": 100}

_lock = threading.Lock()
_state = {
    "zones": [], "errors": [], "updated_at": None, "scan_seconds": None,
    "scans": 0, "sources": {}, "started": False,
}


def fetch_closed(symbol, timeframe):
    """Closed candles only; fail over across configured venues."""
    last_error = "no data"
    for venue in VENUES:
        try:
            df, meta = D.fetch_ohlcv_history(
                venue, symbol, timeframe, C.BARS[timeframe])
        except Exception as exc:
            last_error = f"{venue}: {type(exc).__name__}"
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
    return job, found, venue

def validate_entry_on_5m(symbol, zone_15m):
    """5M वर Structure Confirmation आणि Retest चेक करते"""
    # 5M डेटा आणा
    df_5m, _ = fetch_closed(symbol, "5m")
    
    # Zone च्या जवळ प्राईस आहे का ते पहा
    entry_price = (zone_15m['high'] + zone_15m['low']) / 2
    
    # 5M वर CHoCH/MSS शोधा
    choch_detected = detect_choch(df_5m, zone_15m['direction'])
    
    # 5M वर Retest झाले आहे का ते पहा
    retest_confirmed = check_retest(df_5m, entry_price)
    
    return choch_detected and retest_confirmed

def scan_all():
    started = time.time()
    jobs = [(s, tf) for s in C.SYMBOLS for tf in C.TIMEFRAMES]
    zones, errors, sources = [], [], {}
    
    # सध्याच्या किंमतींचा डेटाबेस तयार करा
    current_prices = {}
    for symbol in C.SYMBOLS:
        try:
            df, _ = D.fetch_ohlcv_history("coindcx", symbol, "5m", 1) 
            if df is not None and len(df) > 0:
                current_prices[symbol] = df['close'].iloc[-1]
        except:
            current_prices[symbol] = 0

    with ThreadPoolExecutor(max_workers=C.FETCH_WORKERS) as pool:
        futures = [(job, pool.submit(scan_one, job)) for job in jobs]
        for job, fut in futures:
            try:
                _, found, venue = fut.result()
                
                # प्रत्येक झोनला current_price ॲड करा
                symbol = job[0]
                curr_price = current_prices.get(symbol, 0)
                
                for row in found:
                    row["source"] = venue
                    row["current_price"] = curr_price
                    
                    # जर 15M चा सेटअप असेल तर 5M वर वॅलिडेट करा
                    if job[1] == "15m":  # फक्त 15M zones साठी
                        is_valid_5m = validate_entry_on_5m(symbol, row)
                        row["signal_status"] = "READY" if is_valid_5m else "WAITING_5M_CONFIRMATION"
                    else:
                        row["signal_status"] = "NO_5M_CHECK"  # 1H आणि 5M साठी
                    
                zones.extend(found)
                sources[f"{job[0]}/{job[1]}"] = venue
            except Exception as exc:
                errors.append({"symbol": job[0], "timeframe": job[1],
                               "error": str(exc)[:200]})

    # आता targets.py ला कॉल करा
    zones = T.attach_trade_plans(zones, C.TRADE_CONFIG)
    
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
        except Exception as exc:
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
        return {k: (list(v) if isinstance(v, list) else v)
                for k, v in _state.items()}
