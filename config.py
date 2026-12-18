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

# Strict technical confirmation rules (signal accuracy only — never weakened).
STRICT_CONFIRMATION = {
    "require_liquidity_sweep": True,
    "require_structure_confirmation": True,
    "require_retest": True,
    "require_ob_fvg_overlap": True,
}

PARAMS = {
    "swing_left": 2,
    "swing_right": 2,
    "body_pct": 0.85,
    "calib_window": 500,
    "max_age": int(os.environ.get("MAX_AGE_BARS", 24)),
    "sweep_window": 24,
    # Entry is calculated from the zone edge, never the midpoint.
    "ob_entry_mode": "zone_edge",
    "require_ob_sweep": True,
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

# Pure technical signal parameters (no position sizing, capital, leverage, or risk gating).
TRADE_CONFIG = {
    "entry_timeframe": "5m",
    "setup_timeframe": "15m",
    "bias_timeframe": "1h",
    "buffer_percent": 0.10,
    "fallback_r": [1.0, 2.0, 3.0],
    "max_targets": 3,
    "5m_swing_left": 2,
    "5m_swing_right": 2,
    "5m_max_confirm_bars": 36,
}
