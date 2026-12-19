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
    """Return one plan per active 15M setup with Smart Validation."""
    cfg = trade_config or {}
    
    # Config सेटिंग्स रीड करा
    require_structure = bool(cfg.get("require_structure_confirmation", True))
    require_retest = bool(cfg.get("require_retest", True))
    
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
        
        # 1H Bias चेक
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
            
            # --- SMART TRIGGER LOGIC ---
            # आपण फक्त Direction आणि Near Price चेक करूया. 
            # Structure/Retest ची गरज नसेल तरीही Trigger मिळेल, पण Status वेगळा असेल.
            candidates = [r for r in triggers
                          if r.get("direction") == setup.get("direction")
                          and bool(r.get("tf_validation"))
                          and _near_setup_price(r, setup, near_pct)]
            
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
            
            # 15M Setup Levels (PLANNED)
            pe = setup.get("entry")
            ps = setup.get("stop")
            planned_valid = False
            
            if _finite_positive(pe) and _finite_positive(ps):
                pe, ps = float(pe), float(ps)
                planned_risk_ok = ps < pe if side == "BUY" else ps > pe
                
                if planned_risk_ok:
                    pt, pm = _hybrid_targets(side, pe, ps, all_zones, fallback_r, max_targets)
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
            
            # --- STATUS DECISION LOGIC (येथे मुख्य बदल आहे) ---
            bias_blockers = [b for b in blockers if b != "WAITING_5M_CONFIRMATION"]
            
            if bias_blockers:
                # 1H Bias किंवा Direction चुकीचा असेल -> WAIT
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
                        # Structure/Retest चेक करा (Optional)
                        is_struct_conf = bool(trigger.get("structure_confirmed", False))
                        is_retest_conf = bool(trigger.get("retest_confirmed", False))
                        
                        targets, method = _hybrid_targets(side, entry, stop, all_zones, fallback_r, max_targets)
                        
                        # जर Structure आणि Retest दोन्ही असतील -> READY (Best Signal)
                        if is_struct_conf and is_retest_conf:
                            plan.update({
                                "state": "READY",
                                "entry": round(entry, 10),
                                "stop": round(stop, 10),
                                "targets": targets,
                                "target_method": method,
                                "entry_source": "5M zone edge (CONFIRMED)",
                            })
                        # जर फक्त एक असेल किंवा काहीही नसेल पण Zone Strong असेल -> PLANNED (Good Signal)
                        else:
                            plan.update({
                                "state": "PLANNED",  # READY ऐवजी PLANNED दाखवूया जेणेकरून तुला कळेल की हे थोडे Risky आहे
                                "entry": round(entry, 10),
                                "stop": round(stop, 10),
                                "targets": targets,
                                "target_method": method,
                                "entry_source": "5M zone edge (UNCONFIRMED)",
                            })
                            # Message जोडा
                            if not is_struct_conf:
                                plan["blockers"].append("No Structure Break (Wait for confirmation)")
                            if not is_retest_conf:
                                plan["blockers"].append("No Retest yet")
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

    def attach_trade_plans(zones, config):
    """
    Attach trade plans to BOTH 15M setups AND 5M triggers directly.
    This allows seeing signals purely on the 5M timeframe if configured.
    """
    if not zones:
        return []

    plans = build_trade_plans(zones, config)
    enhanced = []

    for zone in zones:
        row = dict(zone)
        
        # आता 15m आणि 5m दोन्ही टाइमफ्रेम्ससाठी प्लॅन जोडूया
        if row.get("timeframe") in ["15m", "5m"]:
            key = (row.get("symbol"), row.get("confirmed_at"))
            plan = plans.get(key)
            
            # जर 5M साठी प्लॅन नसेल (कारण तो फक्त 15M साठी बनतो), तर 5M स्वतःचा प्लॅन बनवूया
            if plan is None and row.get("timeframe") == "5m":
                # 5M साठी स्वतंत्र प्लॅन तयार करणे (Simplified Logic)
                side = "BUY" if row.get("direction") == "BULLISH" else "SELL"
                entry = float(row.get("entry"))
                stop = float(row.get("stop"))
                
                # Basic Validation
                if _finite_positive(entry) and _finite_positive(stop):
                    risk_ok = (stop < entry) if side == "BUY" else (stop > entry)
                    if risk_ok:
                        # Simple targets for 5M direct signal
                        risk = abs(entry - stop)
                        targets = [
                            {"price": round(entry + risk * 1.5 if side == "BUY" else entry - risk * 1.5, 10), "source": "1.5R", "rr": 1.5},
                            {"price": round(entry + risk * 2.0 if side == "BUY" else entry - risk * 2.0, 10), "source": "2R", "rr": 2.0},
                        ]
                        plan = {
                            "state": "READY", # Direct 5M signal is considered READY if valid
                            "side": side,
                            "bias": "UNKNOWN", # No 1H bias check here
                            "entry": round(entry, 10),
                            "stop": round(stop, 10),
                            "targets": targets,
                            "blockers": [],
                            "target_method": "DIRECT_5M",
                            "entry_source": "5M Zone Edge (Direct)",
                        }

            if plan is not None:
                row["trade_plan"] = plan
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
