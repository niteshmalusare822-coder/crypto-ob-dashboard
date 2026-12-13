"""config.py — everything tunable in one place.

Detection parameters are the values from btc-eth-smc (mtf_engine.PARAMS).
Two of them are switched OFF here; each line says what the old value was.
"""
import os

# Base symbols. They must exist in data.PAIR_MAP (CoinDCX pair names).
SYMBOLS = ["BTC", "ETH", "SOL", "XRP", "AVAX", "LINK", "DOGE", "ADA", "DEXE",
           "BANK", "BNB", "SUI", "HBAR", "LTC", "BCH", "DOT", "1000PEPE"]

# Zones are scanned on these frames. 1H replaces the 4H of the first version.
TIMEFRAMES = ["1h", "15m"]

# Candles fetched per symbol/timeframe. The displacement threshold is a
# 500-bar trailing quantile, so more history means earlier zones are judged
# on the same footing as recent ones.
BARS = {"1h": 600, "15m": 800}

REFRESH_SECONDS = int(os.environ.get("REFRESH_SECONDS", 120))
FETCH_WORKERS = int(os.environ.get("FETCH_WORKERS", 4))

# Non-active zones kept per symbol/timeframe, newest first, for context.
KEEP_INACTIVE = 5

# "In range" alert: price within this % of a zone edge counts as approaching.
NEAR_PCT = 0.5

PARAMS = {
    # ── unchanged from btc-eth-smc ──────────────────────────────────────
    "swing_left": 1,
    "swing_right": 1,
    "body_pct": 0.85,
    "calib_window": 500,
    "max_age": int(os.environ.get("MAX_AGE_BARS", 24)),   # bars a zone stays valid
    "sweep_window": 24,
    "ob_entry_mode": "50",              # entry = middle of the zone
    "require_ob_sweep": False,
    "require_ob_imbalance": False,
    "imbalance_window": 3,
    "stop_buffer_frac": 0.30,
    "kill_on": "full",                  # zone is mitigated once price trades fully through it
    "early_poi": False,
    "fvg_min_size_atr": 0.0,
    "poi_sources": ["ob", "fvg"],       # OB and FVG are independent zone types
    "require_ob_fvg_overlap": False,    # False: show OB, FVG and OB+FVG separately
    "retest_max_wait": 9,
    "retest_depth": 0.0,
    "confirm_bars": 1,
    "confirm_max_wait": 8,

    # ── switched OFF here (old value in brackets) ───────────────────────
    # These three are why the main dashboard was nearly silent. They decide
    # WHEN a zone may be traded, not whether the zone exists, so a zone
    # dashboard can show the zone first and report the state next to it.
    "require_liquidity_sweep": False,           # [True]
    "require_structure_confirmation": False,    # [True]
    "require_retest": False,                    # [True]
}
