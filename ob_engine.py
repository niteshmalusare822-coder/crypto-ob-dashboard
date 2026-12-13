from statistics import mean
from config import PIVOT_LOOKBACK, DISPLACEMENT_ATR_MULTIPLE, MAX_BLOCK_AGE_BARS

def _atr(candles, end, period=14):
    start = max(1, end - period + 1)
    trs = []
    for i in range(start, end + 1):
        c, p = candles[i], candles[i-1]
        trs.append(max(c["high"]-c["low"], abs(c["high"]-p["close"]), abs(c["low"]-p["close"])))
    return mean(trs) if trs else 0.0

def detect_order_blocks(candles, symbol, timeframe):
    """Conservative candle-based OB candidate detector.
    Bullish: last bearish candle before bullish displacement beyond recent swing high.
    Bearish: last bullish candle before bearish displacement beyond recent swing low.
    """
    found = []
    if len(candles) < 40:
        return found
    start = max(20, len(candles) - MAX_BLOCK_AGE_BARS)
    for i in range(start, len(candles)-1):
        c = candles[i]
        future = candles[i+1:min(i+5, len(candles))]
        if not future:
            continue
        atr = _atr(candles, i)
        if atr <= 0:
            continue
        left = candles[max(0, i-PIVOT_LOOKBACK*3):i]
        if len(left) < PIVOT_LOOKBACK:
            continue
        swing_high = max(x["high"] for x in left)
        swing_low = min(x["low"] for x in left)
        post_high = max(x["high"] for x in future)
        post_low = min(x["low"] for x in future)
        bullish_move = post_high - c["close"]
        bearish_move = c["close"] - post_low

        candidates = []
        if c["close"] < c["open"] and post_high > swing_high and bullish_move >= atr * DISPLACEMENT_ATR_MULTIPLE:
            candidates.append(("BULLISH", c["low"], c["high"], bullish_move/atr))
        if c["close"] > c["open"] and post_low < swing_low and bearish_move >= atr * DISPLACEMENT_ATR_MULTIPLE:
            candidates.append(("BEARISH", c["low"], c["high"], bearish_move/atr))

        for direction, low, high, displacement in candidates:
            later = candles[i+1:]
            if direction == "BULLISH":
                mitigated = any(x["low"] <= high for x in later)
                invalid = any(x["close"] < low for x in later)
            else:
                mitigated = any(x["high"] >= low for x in later)
                invalid = any(x["close"] > high for x in later)
            status = "INVALID" if invalid else ("MITIGATED" if mitigated else "FRESH")
            age = len(candles)-1-i
            freshness = max(0, 30 - min(age, 30))
            score = round(min(100, 35 + min(displacement, 4)*10 + freshness), 1)
            found.append({
                "symbol": symbol, "timeframe": timeframe, "direction": direction,
                "zone_low": round(low, 8), "zone_high": round(high, 8),
                "timestamp": c["timestamp"], "age_bars": age,
                "status": status, "displacement_atr": round(displacement, 2),
                "quality_score": score
            })
    return found
