"""targets.py — causal 1H bias + 5M OB/FVG trade plans.

Both Order Blocks and Fair Value Gaps on 5M are independent setups.
1H is used only for directional bias.
Entry and SL come from the active 5M zone.
Opposing active 5M zones are preferred targets, followed by 1R/2R/3R.

Planning only. No orders are placed.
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
    direction = row.get("direction")
    if direction == "BULLISH":
        return "BUY"
    if direction == "BEARISH":
        return "SELL"
    return None


def _valid_zone(row):
    return (
        row.get("status") == "ACTIVE"
        and _direction(row) is not None
    )


def _plan_key(row):
    """Unique key for each 5M OB/FVG setup."""
    return (
        row.get("symbol"),
        row.get("timeframe"),
        row.get("confirmed_at"),
        row.get("kind"),
        row.get("direction"),
        row.get("zone_low"),
        row.get("zone_high"),
    )


def _zones_overlap(a, b):
    try:
        a_low = float(a.get("zone_low"))
        a_high = float(a.get("zone_high"))
        b_low = float(b.get("zone_low"))
        b_high = float(b.get("zone_high"))

        if not all(math.isfinite(x) for x in (
            a_low, a_high, b_low, b_high
        )):
            return False

        if a_low > a_high or b_low > b_high:
            return False

        return max(a_low, b_low) <= min(a_high, b_high)

    except (TypeError, ValueError):
        return False


def _find_confluence(setup, five_min_zones):
    """Find overlapping same-direction OB and FVG zones."""
    matches = []

    for zone in five_min_zones:
        if zone is setup:
            continue

        if zone.get("direction") != setup.get("direction"):
            continue

        if zone.get("kind") == setup.get("kind"):
            continue

        if _zones_overlap(setup, zone):
            matches.append(zone)

    kinds = {
        str(zone.get("kind", "")).upper()
        for zone in [setup] + matches
    }

    has_ob = any("OB" in kind or "ORDER" in kind for kind in kinds)
    has_fvg = any("FVG" in kind for kind in kinds)

    return {
        "confirmed": has_ob and has_fvg,
        "types": sorted(kinds),
        "count": len(matches),
    }


def _opposing_zone_level(row, side, entry):
    """Return the nearest edge of an opposing zone beyond entry."""
    lo = row.get("zone_low")
    hi = row.get("zone_high")

    if not (_finite_positive(lo) and _finite_positive(hi)):
        return None

    lo = float(lo)
    hi = float(hi)

    if lo > hi:
        return None

    level = lo if side == "BUY" else hi

    if side == "BUY" and level > entry:
        return level

    if side == "SELL" and level < entry:
        return level

    return None


def _hybrid_targets(
    side,
    entry,
    stop,
    zones,
    fallback_r,
    max_targets,
):
    risk = abs(entry - stop)

    stop_is_valid = (
        stop < entry if side == "BUY"
        else stop > entry
    )

    if not _finite_positive(risk) or not stop_is_valid:
        return [], "INVALID_RISK"

    opposing = []

    for row in zones:
        if not _valid_zone(row):
            continue

        if row.get("direction") != (
            "BEARISH" if side == "BUY" else "BULLISH"
        ):
            continue

        level = _opposing_zone_level(row, side, entry)

        if level is not None:
            source = (
                f"5M {row.get('kind', 'ZONE')}"
            )
            opposing.append((level, source))

    opposing.sort(
        key=lambda item: item[0],
        reverse=(side == "SELL"),
    )

    chosen = []

    for level, source in opposing:
        if (
            not chosen
            or abs(level - chosen[-1]["price"]) / entry > 1e-8
        ):
            chosen.append({
                "price": level,
                "source": source,
            })

        if len(chosen) >= max_targets:
            break

    # Fill remaining target slots using R multiples.
    for r in fallback_r:
        try:
            r = float(r)
        except (TypeError, ValueError):
            continue

        if not math.isfinite(r) or r <= 0:
            continue

        level = (
            entry + risk * r
            if side == "BUY"
            else entry - risk * r
        )

        if chosen:
            last = chosen[-1]["price"]

            if side == "BUY" and level <= last:
                continue

            if side == "SELL" and level >= last:
                continue

        chosen.append({
            "price": level,
            "source": f"{r:g}R",
        })

        if len(chosen) >= max_targets:
            break

    valid = []
    last = entry

    for item in chosen:
        level = item["price"]

        directional = (
            level > last if side == "BUY"
            else level < last
        )

        if directional:
            rr = abs(level - entry) / risk

            valid.append({
                "price": round(level, 10),
                "source": item["source"],
                "rr": round(rr, 2),
            })

            last = level

    return valid, "HYBRID"


def build_trade_plans(rows, trade_config=None):
    """
    Build independent trade plans for every active 5M OB/FVG.

    1H = directional bias only.
    5M = setup, entry, SL and targets.
    15M = not required.
    """

    cfg = trade_config or {}

    require_structure = bool(
        cfg.get("require_structure_confirmation", True)
    )

    require_retest = bool(
        cfg.get("require_retest", True)
    )

    fallback_r = cfg.get(
        "fallback_r", [1.0, 2.0, 3.0]
    )

    max_targets = max(
        1, int(cfg.get("max_targets", 3))
    )

    by_symbol_tf = {}

    for row in rows:
        key = (
            row.get("symbol"),
            row.get("timeframe"),
        )
        by_symbol_tf.setdefault(key, []).append(row)

    plans = {}

    symbols = sorted({
        row.get("symbol")
        for row in rows
        if row.get("symbol")
    })

    for symbol in symbols:

        # Only active 5M OB/FVG zones become setups.
        five_min_zones = [
            row
            for row in by_symbol_tf.get((symbol, "5m"), [])
            if _valid_zone(row)
        ]

        # 1H is used only for directional bias.
        htf = [
            row
            for row in by_symbol_tf.get((symbol, "1h"), [])
            if _valid_zone(row)
        ]

        htf.sort(
            key=lambda row: row.get("confirmed_at") or "",
            reverse=True,
        )

        bias = _direction(htf[0]) if htf else None

        bias_dirs = {
            row.get("direction")
            for row in htf[:3]
        }

        bias_conflict = len(bias_dirs) > 1

        # Only active 5M zones are used for opposing targets.
        target_zones = five_min_zones

        for setup in five_min_zones:

            side = _direction(setup)
            blockers = []

            if not bias:
                blockers.append("NO_1H_BIAS")

            elif bias_conflict:
                blockers.append("HTF_CONFLICT")

            elif bias != setup.get("direction"):
                blockers.append("SETUP_AGAINST_1H_BIAS")

            entry = setup.get("entry")
            stop = setup.get("stop")

            plan = {
                "state": "WAIT",
                "side": side,
                "bias": bias,
                "entry_timeframe": "5m",
                "setup_timeframe": "5m",
                "setup_type": setup.get("kind"),
                "entry": None,
                "stop": None,
                "targets": [],
                "blockers": blockers,
                "target_method": "HYBRID",
                "trigger_confirmed_at": setup.get(
                    "confirmed_at"
                ),
                "entry_source": "5M zone edge",
            }

            # Validate 5M entry and SL.
            if not (
                _finite_positive(entry)
                and _finite_positive(stop)
            ):
                blockers.append("INVALID_5M_ENTRY_OR_SL")

            else:
                entry = float(entry)
                stop = float(stop)

                correct_risk = (
                    stop < entry if side == "BUY"
                    else stop > entry
                )

                if not correct_risk:
                    blockers.append("INVALID_5M_ENTRY_OR_SL")

                else:
                    targets, method = _hybrid_targets(
                        side,
                        entry,
                        stop,
                        target_zones,
                        fallback_r,
                        max_targets,
                    )

                    plan.update({
                        "entry": round(entry, 10),
                        "stop": round(stop, 10),
                        "targets": targets,
                        "target_method": method,
                    })

            # OB + FVG overlap confluence.
            confluence = _find_confluence(
                setup,
                five_min_zones,
            )

            plan["confluence"] = confluence

            # Structure and retest validation.
            structure_confirmed = bool(
                setup.get("structure_confirmed", False)
            )

            retest_confirmed = bool(
                setup.get("retest_confirmed", False)
            )

            plan["structure_confirmed"] = structure_confirmed
            plan["retest_confirmed"] = retest_confirmed

            if require_structure and not structure_confirmed:
                blockers.append("WAITING_STRUCTURE_CONFIRMATION")

            if require_retest and not retest_confirmed:
                blockers.append("WAITING_RETEST_CONFIRMATION")

            # Final status.
            invalid_entry = "INVALID_5M_ENTRY_OR_SL" in blockers

            bias_blocked = any(
                code in blockers
                for code in (
                    "NO_1H_BIAS",
                    "HTF_CONFLICT",
                    "SETUP_AGAINST_1H_BIAS",
                )
            )

            if invalid_entry or bias_blocked:
                plan["state"] = "WAIT"

            elif (
                (not require_structure or structure_confirmed)
                and (not require_retest or retest_confirmed)
            ):
                plan["state"] = "READY"

            else:
                plan["state"] = "PLANNED"

            plan["blockers"] = blockers

            # Include unique setup identity to avoid OB/FVG collisions.
            plans[_plan_key(setup)] = plan

    return plans


def attach_trade_plans(zones, config):
    """
    Attach plans to 5M OB/FVG zones.
    Preserve every detected zone in the API response.
    No orders are placed.
    """

    if not zones:
        return []

    plans = build_trade_plans(zones, config)
    enhanced = []

    for zone in zones:
        row = dict(zone)

        if row.get("timeframe") == "5m":

            plan = plans.get(_plan_key(row))

            if plan is not None:
                row["trade_plan"] = plan

                row["signal_status"] = plan.get(
                    "state", "WAIT"
                )

                row["entry"] = plan.get("entry")
                row["stop"] = plan.get("stop")
                row["stop_loss"] = plan.get("stop")

                targets = plan.get("targets", [])

                row["targets"] = targets

                row["take_profit"] = (
                    targets[0]["price"] if targets else None
                )

                row["rr_ratio"] = (
                    f"1:{targets[0]['rr']}"
                    if targets else None
                )

                row["signal_type"] = "MANUAL_SIGNAL"

        enhanced.append(row)

    return enhanced
