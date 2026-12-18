"""zones.py — Order Block, Fair Value Gap, and linked 5M confirmation detection.

Preserves btc-eth-smc detection parity (find_setups, active_setups_at, detect_zones)
while adding parent-linked 5M retest + CHoCH/MSS confirmation for 15M setups.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

import poi_factors as poi
from config import PARAMS

TF_MINUTES = {"5m": 5, "15m": 15, "1h": 60}


def _calibrate(df, p, calib_end=None):
    """Per-bar displacement threshold from a trailing window."""
    return poi.rolling_body_threshold(
        df, window=p.get("calib_window", 500), target_pct=p["body_pct"])


def _ns(series):
    """Every timestamp in this project, as int64 nanoseconds since the epoch."""
    out = pd.to_datetime(series, errors="coerce")
    try:
        if getattr(out.dtype, "tz", None) is not None:
            out = out.dt.tz_localize(None)
    except (AttributeError, TypeError):
        pass
    return ((out - pd.Timestamp("1970-01-01")) // pd.Timedelta(1, "ns")).astype("int64")


def _ts(series):
    """Real Timestamps, for display and for comparing against setup windows."""
    out = pd.to_datetime(series, errors="coerce")
    try:
        if getattr(out.dtype, "tz", None) is not None:
            out = out.dt.tz_localize(None)
    except (AttributeError, TypeError):
        pass
    return out


@dataclass
class Setup:
    ts: pd.Timestamp
    side: str            # 'bull' | 'bear'
    zone_top: float
    zone_bottom: float
    ote_low: float
    ote_high: float
    stop_level: float
    entry_level: float
    entry_mode: str
    imbalance: bool
    confirmed_ts: pd.Timestamp
    armed_ts: pd.Timestamp
    expires_ts: pd.Timestamp
    has_fvg: bool
    swept: bool
    dead_ts: object = None    # when price invalidated the zone, if it did
    retest_ts: object = None  # when price first returned into the POI
    state: str = "READY"      # READY | WAITING_FOR_RETEST | RETESTED | DEAD
    poi_quality: str = "OB"   # OB | OB+FVG


def _ob_has_overlapping_fvg(ob, fvgs):
    """True when a same-side FVG left by the OB's own displacement leg overlaps it."""
    bos_idx = ob.meta.get("bos_idx")
    if bos_idx is None:
        return False
    for f in fvgs:
        if f.side != ob.side:
            continue
        if not (ob.formed_idx <= f.formed_idx <= bos_idx):
            continue
        if f.confirmed_idx > ob.confirmed_idx:
            continue
        if f.bottom <= ob.top and f.top >= ob.bottom:
            return True
    return False


def _confirm_structure(df, breaks, swings, p):
    """A break is only a structure SHIFT once the market builds on it."""
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    closes = df["close"].to_numpy()
    n = len(df)
    need = int(p.get("confirm_bars", 2))
    wait = int(p.get("confirm_max_wait", 12))

    kept, at = [], {}
    for b in breaks:
        i = b.idx
        last = min(i + wait, n - 1)
        if last - i < need:
            continue

        ref_high, ref_low, level = highs[i], lows[i], b.level
        got_pullback, pull_extreme = False, None
        shift_at, done = None, None

        for j in range(i + 1, last + 1):
            if b.side == "bull" and closes[j] < level:
                break
            if b.side == "bear" and closes[j] > level:
                break

            if shift_at is not None:
                if j - shift_at >= need:
                    done = j
                    break
                continue

            if b.side == "bull":
                if not got_pullback:
                    if lows[j] < lows[j - 1]:
                        got_pullback, pull_extreme = True, lows[j]
                else:
                    pull_extreme = min(pull_extreme, lows[j])
                    if pull_extreme > ref_low and highs[j] > ref_high:
                        shift_at = j
                        if need == 0:
                            done = j
                            break
            else:
                if not got_pullback:
                    if highs[j] > highs[j - 1]:
                        got_pullback, pull_extreme = True, highs[j]
                else:
                    pull_extreme = max(pull_extreme, highs[j])
                    if pull_extreme < ref_high and lows[j] < ref_low:
                        shift_at = j
                        if need == 0:
                            done = j
                            break

        if done is not None:
            kept.append(b)
            at[b.idx] = done
    return kept, at


def find_setups(df_15m, p=None, calib_end=None):
    """Displacement/BOS -> OB or FVG POI, with liquidity sweep, structure shift, and retest."""
    p = {**PARAMS, **(p or {})}
    df = poi.add_candle_metrics(df_15m)
    thr = _calibrate(df, p, calib_end)
    swings = poi.find_swings(df, p["swing_left"], p["swing_right"])
    bos = poi.find_bos(df, swings, body_threshold=thr, require_displacement=True)

    breaks = [b for b in bos if not b.is_sweep]
    sweeps = [b for b in bos if b.is_sweep]

    kept = []
    bos_swept_map = {}
    require_sweep = bool(p.get("require_liquidity_sweep", True))
    for b in breaks:
        want = "bear" if b.side == "bull" else "bull"
        swept = any(
            s.side == want and 0 < b.idx - s.idx <= p["sweep_window"]
            for s in sweeps
        )
        if (not require_sweep) or swept:
            kept.append(b)
            bos_swept_map[b.idx] = swept

    confirm_at = {}
    if p.get("require_structure_confirmation"):
        kept, confirm_at = _confirm_structure(df, kept, swings, p)

    use_ob = "ob" in p.get("poi_sources", ["ob"])
    use_fvg = "fvg" in p.get("poi_sources", ["ob"])
    strict_overlap = bool(p.get("require_ob_fvg_overlap", True))
    if strict_overlap:
        use_ob, use_fvg = True, False

    obs = poi.find_order_blocks(
        df, kept,
        lookback=p.get("ob_lookback", 30),
        require_sweep=p.get("require_ob_sweep", True),
        require_imbalance=p.get("require_ob_imbalance", False),
        imbalance_window=p.get("imbalance_window", 3))

    for z in obs:
        b_idx = z.meta.get("bos_idx")
        if b_idx in bos_swept_map:
            z.meta["bos_swept"] = bos_swept_map[b_idx]

    strict_structure = bool(p.get("require_structure_confirmation", True))
    allow_early_poi = bool(p.get("early_poi", False)) and not strict_structure
    if allow_early_poi:
        early = poi.find_displacement_pois(df, body_threshold=thr)
        if not use_ob:
            early = [z for z in early if z.kind != "ob"]
        if not use_fvg:
            early = [z for z in early if z.kind != "fvg"]
        obs.extend(early)

    fvgs = poi.find_fvgs(df, body_threshold=thr, require_displacement=True)

    if not use_ob:
        obs = [z for z in obs if z.kind != "ob"]

    if use_fvg:
        look = int(p.get("ob_lookback", 30))
        floor_atr = float(p.get("fvg_min_size_atr", 0.0))
        rng = (df["high"] - df["low"]).rolling(14, min_periods=5).mean().to_numpy()
        claimed = {(z.kind, z.formed_idx) for z in obs}
        for ev in kept:
            for f in fvgs:
                if f.side != ev.side:
                    continue
                if not (ev.idx - look <= f.formed_idx <= ev.idx):
                    continue
                if ("fvg", f.formed_idx) in claimed:
                    continue
                if floor_atr > 0:
                    a = rng[f.formed_idx]
                    if not np.isfinite(a) or a <= 0 or (f.top - f.bottom) < floor_atr * a:
                        continue
                f.confirmed_idx = max(f.confirmed_idx, ev.idx)
                f.meta["from_break_idx"] = ev.idx
                f.meta["bos_swept"] = bos_swept_map.get(ev.idx, False)
                obs.append(f)
                claimed.add(("fvg", f.formed_idx))
                break

    obs.sort(key=lambda z: z.confirmed_idx)

    ts = _ts(df["ts"]).to_numpy()
    bar = pd.Timedelta(minutes=TF_MINUTES[p.get("tf", "15m")])

    if confirm_at:
        for z in obs:
            key = z.meta.get("from_break_idx", z.confirmed_idx)
            c = confirm_at.get(key)
            if c is not None and c > z.confirmed_idx:
                z.confirmed_idx = c
        obs.sort(key=lambda z: z.confirmed_idx)

    for i in range(len(df)):
        poi.update_zones(obs, df, i, p.get("kill_on", "full"))

    retest_idx = {}
    if p.get("require_retest"):
        hi_a = df["high"].to_numpy()
        lo_a = df["low"].to_numpy()
        wait = int(p.get("retest_max_wait", 9))
        depth = float(p.get("retest_depth", 0.0))
        for z in obs:
            span = z.top - z.bottom
            edge = (z.top - span * depth) if z.side == "bull" \
                else (z.bottom + span * depth)
            last = min(z.confirmed_idx + wait, len(df) - 1)
            if z.dead_idx is not None:
                last = min(last, z.dead_idx - 1)
            for j in range(z.confirmed_idx + 1, last + 1):
                overlaps_zone = (hi_a[j] >= z.bottom and lo_a[j] <= z.top)
                reaches_depth = (lo_a[j] <= edge) if z.side == "bull" \
                    else (hi_a[j] >= edge)
                if overlaps_zone and reaches_depth:
                    retest_idx[id(z)] = j
                    break

    setups = []
    for z in obs:
        if z.kind == "ob" and strict_overlap:
            has_fvg = _ob_has_overlapping_fvg(z, fvgs)
            if not has_fvg:
                continue
        elif z.kind == "ob":
            bos_idx = z.meta.get("bos_idx")
            has_fvg = any(
                f.meta.get("from_break_idx") == bos_idx
                and f.confirmed_idx <= z.confirmed_idx
                and poi.dragon_fruit(z, f)
                for f in fvgs
            )
        else:
            has_fvg = False

        mode = p.get("ob_entry_mode", "zone_edge")
        entry = z.entry_at(mode)
