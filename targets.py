---

#### 3. `targets.py`
```python
"""targets.py — causal 1H bias + 15M OB/FVG setup + linked 5M confirmation.

Generates pure technical BUY / SELL / WAIT signals without risk-management,
position-sizing, leverage, or reward-ratio gating.
"""
from __future__ import annotations

import math

import numpy as np

import config as C
import zones as Z


def _finite_positive(value):
    try:
        x = float(value)
        return math.isfinite(x) and x > 0
    except (TypeError, ValueError):
        return False


def _direction(row):
    return "BUY" if row.get("direction") == "BULLISH" else "SELL"


def _valid_zone(row):
    return row.get("status") == "ACTIVE"


def determine_1h_bias(htf_zones, df_1h=None):
    """Determine 1H market direction: BULLISH, BEARISH, or NEUTRAL."""
    active_1h = [r for r in (htf_zones or []) if _valid_zone(r)]
    active_1h.sort(key=lambda r: r.get("confirmed_at", ""), reverse=True)

    # Prefer the freshest active OB+FVG zone on 1H, then freshest active 1H zone.
    ob_fvg_1h = [r for r in active_1h if r.get("kind") == "OB+FVG"]
    chosen = ob_fvg_1h[0] if ob_fvg_1h else (active_1h[0] if active_1h else None)

    zone_dir = chosen.get("direction") if chosen else None

    # Cross-check with 1H swing market structure when 1H candles are available.
    struct_dir = None
    if df_1h is not None and len(df_1h) >= 30:
        highs = df_1h["high"].to_numpy(dtype=float)
        lows = df_1h["low"].to_numpy(dtype=float)
        closes = df_1h["close"].to_numpy(dtype=float)
        prev_high = float(np.max(highs[-25:-5]))
        prev_low = float(np.min(lows[-25:-5]))
        last_close = float(closes[-1])
        if last_close > prev_high:
            struct_dir = "BULLISH"
        elif last_close < prev_low:
            struct_dir = "BEARISH"

    if zone_dir and struct_dir:
        return zone_dir if zone_dir == struct_dir else "NEUTRAL"
    if zone_dir in ("BULLISH", "BEARISH"):
        return zone_dir
    if struct_dir in ("BULLISH", "BEARISH"):
        return struct_dir
    return "NEUTRAL"


def _opposing_zone_level(row, side, entry):
    """Use the near edge of an opposing zone, only if it is beyond entry."""
    lo, hi = row.get("zone_low"), row.get("zone_high")
    if not (_finite_positive(lo) and _finite_positive(hi)):
        return None
    level = float(lo) if side == "BUY" else float(hi)
    if side == "BUY" and level > entry:
        return level
    if side == "SELL" and level < entry:
        return level
    return None


def _hybrid_targets(side, entry, stop, zones, fallback_r, max_targets):
    """Compute informational technical reference targets (never used to block signals)."""
    risk = abs(entry - stop)
    stop_is_valid = (stop < entry) if side == "BUY" else (stop > entry)
    if not _finite_positive(risk) or not stop_is_valid:
        return [], "REFERENCE_ONLY"

    opposing = []
    for row in zones:
        if not _valid_zone(row):
            continue
        if row.get("direction") == ("BEARISH" if side == "BUY" else "BULLISH"):
            level = _opposing_zone_level(row, side, entry)
            if level is not None:
                opposing.append((level, f"{row.get('timeframe')} {row.get('kind')}"))
    opposing.sort(key=lambda item: item[0], reverse=(side == "SELL"))

    chosen = []
    for level, source in opposing:
        if not chosen or abs(level - chosen[-1]["price"]) / entry > 1e-8:
            chosen.append({"price": level, "source": source})
        if len(chosen) >= max_targets:
            break

    for r in fallback_r:
        level = entry + risk * float(r) if side == "BUY" else entry - risk * float(r)
        if side == "BUY" and level <= entry:
            continue
        if side == "SELL" and level >= entry:
            continue
        if chosen:
            last = chosen[-1]["price"]
            if (side == "BUY" and level <= last) or (side == "SELL" and level >= last):
                continue
        chosen.append({"price": level, "source": f"{r:g}R"})
        if len(chosen) >= max_targets:
            break

    valid = []
    last = entry
    for item in chosen:
        level = item["price"]
        if (side == "BUY" and level > last) or (side == "SELL" and level < last):
            rr = abs(level - entry) / risk
            valid.append({
                "price": round(level, 10),
                "source": item["source"],
                "rr": round(rr, 2),
            })
            last = level
    return valid, "HYBRID"


def build_trade_plans(rows, trade_config=None, frames=None):
    """Evaluate every active 15M setup against 1H bias + linked 5M CHoCH/MSS & retest.

    Final signal is strictly BUY, SELL, or WAIT.
    Never triggers BUY/SELL on proximity alone or on unlinked 5M zones.
    """
    cfg = trade_config or {}
    frames = frames or {}
    fallback_r = cfg.get("fallback_r", [1.0, 2.0, 3.0])
    max_targets = int(cfg.get("max_targets", 3))

    require_sweep = bool(C.STRICT_CONFIRMATION["require_liquidity_sweep"])
    require_overlap = bool(C.STRICT_CONFIRMATION["require_ob_fvg_overlap"])
    require_struct = bool(C.STRICT_CONFIRMATION["require_structure_confirmation"])
    require_retest = bool(C.STRICT_CONFIRMATION["require_retest"])

    by_symbol_tf = {}
    for row in rows:
        by_symbol_tf.setdefault((row.get("symbol"), row.get("timeframe")), []).append(row)

    plans = {}
    symbols = sorted({r.get("symbol") for r in rows if r.get("symbol")})
    for symbol in symbols:
        setups = [r for r in by_symbol_tf.get((symbol, "15m"), []) if _valid_zone(r)]
        htf = [r for r in by_symbol_tf.get((symbol, "1h"), []) if _valid_zone(r)]
        all_zones = htf + setups

        df_1h = frames.get((symbol, "1h"))
        df_5m = frames.get((symbol, "5m"))
        bias = determine_1h_bias(htf, df_1h=df_1h)

        for setup in setups:
            setup_dir = setup.get("direction")  # BULLISH | BEARISH
            side = _direction(setup)            # BUY | SELL
            blockers = []

            # 1. 1H Bias check
            if bias == "NEUTRAL":
                blockers.append("NEUTRAL_1H_BIAS")
            elif bias != setup_dir:
                blockers.append("SETUP_AGAINST_1H_BIAS")

            # 2. 15M Setup quality checks (OB+FVG overlap & liquidity sweep)
            has_overlap = (setup.get("kind") == "OB+FVG") or bool(setup.get("has_fvg"))
            has_sweep = bool(setup.get("swept"))

            if require_overlap and not has_overlap:
                blockers.append("MISSING_15M_OB_FVG_OVERLAP")
            if require_sweep and not has_sweep:
                blockers.append("MISSING_LIQUIDITY_SWEEP")

            # 3. Parent-linked 5M confirmation (retest of THIS 15M zone + 5M CHoCH/MSS)
            confirm_5m = Z.confirm_5m_for_15m_setup(df_5m, setup, cfg)
            retest_ok = bool(confirm_5m.get("retest_confirmed"))
            choch_ok = bool(confirm_5m.get("choch_confirmed"))
            setup_still_valid = bool(confirm_5m.get("valid", True))

            if not setup_still_valid:
                blockers.append(confirm_5m.get("reason", "SETUP_15M_INVALIDATED"))
            else:
                if require_retest and not retest_ok:
                    blockers.append("WAITING_5M_RETEST")
                if require_struct and not choch_ok:
                    blockers.append("WAITING_5M_CHOCH_MSS")

            # Technical reference levels (informational only; never block signals)
            ref_entry = confirm_5m.get("entry") if confirm_5m.get("confirmed") else setup.get("entry")
            ref_stop = confirm_5m.get("stop") if confirm_5m.get("confirmed") else setup.get("stop")
            targets = []
            target_method = "HYBRID"
            if _finite_positive(ref_entry) and _finite_positive(ref_stop):
                ref_entry, ref_stop = float(ref_entry), float(ref_stop)
                targets, target_method = _hybrid_targets(
                    side, ref_entry, ref_stop, all_zones, fallback_r, max_targets
                )
            else:
                ref_entry = float(setup["entry"]) if _finite_positive(setup.get("entry")) else None
                ref_stop = float(setup["stop"]) if _finite_positive(setup.get("stop")) else None

            # Final signal decision: strictly BUY, SELL, or WAIT
            all_confirmed = (
                len(blockers) == 0
                and setup_still_valid
                and (not require_overlap or has_overlap)
                and (not require_sweep or has_sweep)
                and (not require_retest or retest_ok)
                and (not require_struct or choch_ok)
                and bias in ("BULLISH", "BEARISH")
                and bias == setup_dir
            )
            final_signal = side if all_confirmed else "WAIT"

            plan = {
                "signal": final_signal,
                "state": final_signal,
                "side": side,
                "bias": bias,
                "entry_timeframe": "5m",
                "setup_timeframe": "15m",
                "entry": round(ref_entry, 10) if ref_entry is not None else None,
                "stop": round(ref_stop, 10) if ref_stop is not None else None,
                "targets": targets,
                "blockers": blockers,
                "target_method": target_method,
                "trigger_confirmed_at": confirm_5m.get("confirmed_at"),
                "retest_confirmed_at": confirm_5m.get("retest_at"),
                "checks": {
                    "bias_1h": bias,
                    "bias_aligned": bool(bias == setup_dir),
                    "ob_fvg_overlap": bool(has_overlap),
                    "liquidity_sweep": bool(has_sweep),
                    "retest_5m": bool(retest_ok),
                    "choch_5m": bool(choch_ok),
                    "setup_valid": bool(setup_still_valid),
                },
                "entry_source": "5M CHoCH/MSS + Retest" if all_confirmed else "15M Technical Zone",
            }