"""targets.py — causal 1H bias + 15M POI + 5M trigger and hybrid targets.

This module only produces planning levels. It never places orders.
A 5M trigger is an active, same-direction 5M OB/FVG zone while the latest
closed 5M price is inside/near the active 15M POI. Entry and SL come from
that 5M zone. Opposing active 1H/15M zones are preferred targets; missing
target slots fall back to valid 1R/2R/3R levels.
"""
from __future__ import annotations

import math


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


def _near_setup_price(trigger, setup, near_pct):
    price = trigger.get("price")
    lo, hi = setup.get("zone_low"), setup.get("zone_high")
    if not all(_finite_positive(v) for v in (price, lo, hi)):
        return False
    if float(lo) <= float(price) <= float(hi):
        return True
    distance = min(abs(float(price) - float(lo)),
                   abs(float(price) - float(hi))) / float(price) * 100.0
    return distance <= near_pct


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
    risk = abs(entry - stop)
    stop_is_valid = (stop < entry) if side == "BUY" else (stop > entry)
    if not _finite_positive(risk) or not stop_is_valid:
        return [], "INVALID_RISK"
    opposing = []
    for row in zones:
        if not _valid_zone(row):
            continue
        if row.get("direction") == ("BEARISH" if side == "BUY" else "BULLISH"):
            level = _opposing_zone_level(row, side, entry)
            if level is not None:
                opposing.append((level, f"{row.get('timeframe')} {row.get('kind')}"))
    opposing.sort(key=lambda item: item[0], reverse=(side == "SELL"))

    # Prefer nearest distinct opposing POI targets.
    chosen = []
    for level, source in opposing:
        if not chosen or abs(level - chosen[-1]["price"]) / entry > 1e-8:
            chosen.append({"price": level, "source": source})
        if len(chosen) >= max_targets:
            break

    # Fill only missing slots with R levels that extend beyond the last target.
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

    # Validate strict directional ordering; do not publish malformed targets.
    valid = []
    last = entry
    for item in chosen:
        level = item["price"]
        if (side == "BUY" and level > last) or (side == "SELL" and level < last):
            rr = abs(level - entry) / risk
            valid.append({"price": round(level, 10), "source": item["source"],
                          "rr": round(rr, 2)})
            last = level
    return valid, "HYBRID"


def build_trade_plans(rows, trade_config=None):
    """Return one plan per active 15M setup, keyed by symbol + confirmed_at."""
    cfg = trade_config or {}
    
    # --- येथे Config वापरणे सुरू करा ---
    # जर config.py मध्ये False असेल, तर हे चेक स्किप होतील
    require_structure = bool(cfg.get("require_structure_confirmation", True))
    require_retest = bool(cfg.get("require_retest", True))
    # -------------------------------

    near_pct = float(cfg.get("near_zone_pct", 0.15))
    fallback_r = cfg.get("fallback_r", [1.0, 2.0, 3.0])
    max_targets = int(cfg.get("max_targets", 3))
    
    by_symbol_tf = {}
    for row in rows:
        by_symbol_tf.setdefault((row.get("symbol"), row.get("timeframe")), []).append(row)
    
    plans = {}
    symbols = sorted({r.get("symbol") for r in rows if r.get("symbol")})
    
    for symbol in symbols:
        setups = [r for r in by_symbol_tf.get((symbol, "15m"), []) if _valid_zone(r)]
        htf = [r for r in by_symbol_tf.get((symbol, "1h"), []) if _valid_zone(r)]
        triggers = [r for r in by_symbol_tf.get((symbol, "5m"), []) if _valid_zone(r)]
        all_zones = htf + [r for r in by_symbol_tf.get((symbol, "15m"), []) if _valid_zone(r)]
        
        # Latest active 1H zone defines bias.
        htf.sort(key=lambda r: r.get("confirmed_at", ""), reverse=True)
        bias_dirs = {r.get("direction") for r in htf[:3]}
        bias = htf[0].get("direction") if htf else None
        bias_conflict = len(bias_dirs) > 1
        
        for setup in setups:
            side = _direction(setup)
            blockers = []
            
            if not bias:
                blockers.append("NO_1H_BIAS")
            elif bias_conflict:
                blockers.append("HTF_CONFLICT")
            elif bias != setup.get("direction"):
                blockers.append("SETUP_AGAINST_1H_BIAS")
            
            # --- येथे Logic बदलले आहे (Config नुसार) ---
            candidates = [r for r in triggers
                          if r.get("direction") == setup.get("direction")
                          and bool(r.get("tf_validation"))
                          # जर require_structure=False असेल, तर हा भाग स्किप होईल
                          and (not require_structure or bool(r.get("structure_confirmed")))
                          # जर require_retest=False असेल, तर हा भाग स्किप होईल
                          and (not require_retest or bool(r.get("retest_confirmed")))
                          and _near_setup_price(r, setup, near_pct)]
            # -----------------------------------------
            
            candidates.sort(key=lambda r: r.get("confirmed_at", ""), reverse=True)
            trigger = candidates[0] if candidates else None
            
            if not trigger:
                blockers.append("WAITING_5M_CONFIRMATION")
            
            plan = {
                "state": "WAIT",
                "side": side,
                "bias": bias,
                "entry_timeframe": "5m",
                "setup_timeframe": "15m",
                "entry": None, "stop": None,
                "targets": [],
                "blockers": blockers,
                "target_method": "HYBRID",
                "trigger_confirmed_at": trigger.get("confirmed_at") if trigger else None,
                "entry_source": "5M zone edge",
            }
            
            # 15M setup levels are informational until a valid 5M trigger appears.
            pe = setup.get("entry")
            ps = setup.get("stop")
            planned_valid = False
            
            if _finite_positive(pe) and _finite_positive(ps):
                pe, ps = float(pe), float(ps)
                planned_risk_ok = ps < pe if side == "BUY" else ps > pe
                
                if planned_risk_ok:
                    pt, pm = _hybrid_targets(
                        side, pe, ps, all_zones, fallback_r, max_targets
                    )
                    plan.update({
                        "entry": round(pe, 10),
                        "stop": round(ps, 10),
                        "targets": pt,
                        "target_method": pm,
                        "entry_source": "15M zone edge (PLANNED)",
                    })
                    planned_valid = True
                else:
                    plan["blockers"].append("INVALID_15M_ENTRY_OR_SL")
            else:
                plan["blockers"].append("INVALID_15M_ENTRY_OR_SL")
            
            # Ignore only the missing-trigger blocker when deciding whether the
            # 1H bias permits planning. HTF/setup conflicts always remain WAIT.
            bias_blockers = [
                b for b in blockers if b != "WAITING_5M_CONFIRMATION"
            ]
            
            if bias_blockers:
                plan["state"] = "WAIT"
            elif trigger:
                entry = trigger.get("entry")
                stop = trigger.get("stop")
                
                if not (_finite_positive(entry) and _finite_positive(stop)):
                    plan["blockers"].append("INVALID_5M_ENTRY_OR_SL")
                    plan["state"] = "PLANNED" if planned_valid else "WAIT"
                else:
                    entry, stop = float(entry), float(stop)
                    correct_risk = stop < entry if side == "BUY" else stop > entry
                    
                    if not correct_risk:
                        plan["blockers"].append("INVALID_5M_ENTRY_OR_SL")
                        plan["state"] = "PLANNED" if planned_valid else "WAIT"
                    else:
                        targets, method = _hybrid_targets(
                            side, entry, stop, all_zones, fallback_r, max_targets
                        )
                        plan.update({
                            "state": "READY",
                            "entry": round(entry, 10),
                            "stop": round(stop, 10),
                            "targets": targets,
                            "target_method": method,
                            "entry_source": "5M zone edge",
                        })
            else:
                plan["state"] = "PLANNED" if planned_valid else "WAIT"
            
            key = (symbol, setup.get("confirmed_at"))
            plans[key] = plan
    
    return plans


def attach_trade_plans(zones, config):
    """
    Attach a 1H-bias / 15M-setup / 5M-confirmation plan to each 15M setup.
    Keep every detected zone in the API response. No orders are placed.
    """
    if not zones:
        return []

    plans = build_trade_plans(zones, config)
    enhanced = []
    for zone in zones:
        row = dict(zone)
        if row.get("timeframe") == "15m":
            key = (row.get("symbol"), row.get("confirmed_at"))
            plan = plans.get(key)
            if plan is not None:
                row["trade_plan"] = plan
                # Legacy-friendly aliases for existing dashboard consumers.
                row["signal_status"] = plan.get("state", "WAIT")
                row["entry"] = plan.get("entry")
                row["stop"] = plan.get("stop")
                row["stop_loss"] = plan.get("stop")
                targets = plan.get("targets", [])
                row["targets"] = targets
                row["take_profit"] = targets[0]["price"] if targets else None
                row["rr_ratio"] = (f"1:{targets[0]['rr']}" if targets else None)
                row["signal_type"] = "MANUAL_SIGNAL"
        enhanced.append(row)
    return enhanced
