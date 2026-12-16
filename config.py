"""Dashboard configuration. Keep symbols aligned with data.PAIR_MAP."""
import os

SYMBOLS = ["BTC", "ETH", "SOL", "XRP", "AVAX", "LINK", "DOGE", "ADA", "DEXE",
           "BANK", "BNB", "SUI", "HBAR", "LTC", "BCH", "DOT", "1000PEPE"]

# 1H = directional bias, 15M = POI setup, 5M = execution trigger.
TIMEFRAMES = ["1h", "15m", "5m"]
BARS = {"1h": 600, "15m": 800, "5m": 1200}

REFRESH_SECONDS = int(os.environ.get("REFRESH_SECONDS", 120))
FETCH_WORKERS = int(os.environ.get("FETCH_WORKERS", 4))
KEEP_INACTIVE = 5
NEAR_PCT = 0.5

PARAMS = {
    "swing_left": 2,
    "swing_right": 2,
    "body_pct": 0.85,
    "calib_window": 500,
    "max_age": int(os.environ.get("MAX_AGE_BARS", 24)),
    "sweep_window": 24,
    # Entry is calculated from the 5M zone edge, never the 15M midpoint.
    "ob_entry_mode": "zone_edge",
    "require_ob_sweep": False,
    "require_ob_imbalance": False,
    "imbalance_window": 3,
    "stop_buffer_frac": 0.30,
    "kill_on": "full",
    "early_poi": False,
    "fvg_min_size_atr": 0.0,
    "poi_sources": ["ob", "fvg"],
    "require_ob_fvg_overlap": True,
    "retest_max_wait": 9,
    "retest_depth": 0.0,
    "confirm_bars": 1,
    "confirm_max_wait": 8,
    "require_liquidity_sweep": True,
    "require_structure_confirmation": True,
    "require_retest": True,
}

# Execution-plan controls (not exchange orders).
TRADE_CONFIG = {
    "entry_timeframe": "5m",
    "setup_timeframe": "15m",
    "bias_timeframe": "1h",
    "near_zone_pct": 0.40,
    "fallback_r": [1.0, 2.0, 3.0],
    "max_targets": 3,
}

# config.py च्या शेवटी हे ॲड करा

# Goldman Rule Configuration
TRADE_CONFIG = {
    "risk_percent": 0.01,       # 1% Risk per trade
    "reward_ratio": 2.0,        # 1:2 Risk to Reward Ratio
    "default_account_balance": 1000, # Default capital for calculation (User can change this later)
    "buffer_percent": 0.10,     # 10% buffer for Stop Loss beyond zone
    "confirmation_distance_pct": 1.5 # If price is within 1.5% of entry, status = READY
}



