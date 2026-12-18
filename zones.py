"""zones.py — Order Block and Fair Value Gap detection only.

The detection code below is copied unchanged from the btc-eth-smc repository
(mtf_engine.py: find_setups and its helpers), so a zone found here is the same
zone the main scanner would find with the same parameters. The ONLY edit is that
find_setups used a hard-coded 15M bar length; it now reads it from p["tf"] so the
same code can run on 1H frames.

There is no 1H bias, no regime filter and no 5M trigger in this file. A zone
here is a point of interest, not a trade instruction.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

import poi_factors as poi
from config import PARAMS

TF_MINUTES = {"5m": 5, "15m": 15, "1h": 60}


def _calibrate(df, p, calib_end=None):
    """Per-bar displacement threshold from a trailing window.

    PARITY. Earlier versions calibrated once per run: the backtest used its
    in-sample slice, live used its whole frame. Both were causal, but they
    produced DIFFERENT numbers, so the same candle could pass the displacement
    filter live and fail it in the backtest. Shared decide() logic does not
    help if the two sides are fed different thresholds.

    A trailing rolling quantile is identical in both. At bar t the threshold
    comes from the `calib_window` bars strictly before t, whether those bars
    arrived from a websocket or from a CSV. calib_end is accepted and ignored,
    kept only so older callers do not break.
    """
    return poi.rolling_body_threshold(
        df, window=p.get("calib_window", 500), target_pct=p["body_pct"])


def _ns(series):
    """Every timestamp in this project, as int64 nanoseconds since the epoch.

    Not datetime64. merge_asof refuses to join datetime64[ns] against [us] or
    [ms], and which resolution you get depends on the pandas version, the
    Python version and which venue answered. Chasing that with astype() means
    the code breaks again the next time any of those three changes.

    Integers have one dtype. Merging on int64 cannot mismatch, on any pandas.
    """
    out = pd.to_datetime(series, errors="coerce")
    try:
        if getattr(out.dtype, "tz", None) is not None:
            out = out.dt.tz_localize(None)
    except (AttributeError, TypeError):
        pass
    # NOT .astype("int64"): that returns the raw underlying integer in
    # WHATEVER unit the column happens to carry, so a seconds-resolution
    # column and a nanosecond one produce numbers a billion times apart and
    # the merge silently finds nothing. Dividing by a Timedelta is explicit
    # about the unit and behaves the same on every pandas version.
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
    # Causal timestamp when this POI becomes known/armed (the candle close).
    armed_ts: pd.Timestamp
    expires_ts: pd.Timestamp
    has_fvg: bool
    swept: bool
    dead_ts: object = None    # when price invalidated the zone, if it did
    retest_ts: object = None  # when price first returned into the POI
    state: str = "READY"      # READY | WAITING_FOR_RETEST | RETESTED | DEAD
    poi_quality: str = "OB"   # OB | OB+FVG


def _ob_has_overlapping_fvg(ob, fvgs):
    """True when a same-side FVG left by the OB's own displacement leg overlaps it.

    * same side
    * formed between the OB candle and the structure break (the leg that made it)
    * already known when the OB is armed (fvg.confirmed_idx <= ob.confirmed_idx)
    * genuine price overlap: fvg.bottom <= ob.top and fvg.top >= ob.bottom.
      Touching within a tolerance (poi.dragon_fruit) does NOT count.
    """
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
    """A break is only a structure SHIFT once the market builds on it.

    For a bull BOS at bar b, all three must happen within confirm_max_wait
    bars, and only then is the setup tradeable:

        1. no candle CLOSES back below the broken level
        2. a higher low forms   (a pullback low above the break bar's low)
        3. a higher high prints (above the high of the break candle)

    Bear is the mirror.

    THE COST, STATED PLAINLY. The expensive part is not the rejected breaks,
    it is the DELAY. A setup confirmed at bar b+5 cannot be traded at bar b,
    so price has already moved by the time the zone opens. The confirmation
    bar is returned separately and applied to the zone, because leaving the
    zone tradeable from b would let the backtest act on a confirmation that
    had not happened yet.

    b.idx is deliberately NOT moved: find_order_blocks searches backwards from
    b.idx for the last opposite-colour candle, so shifting it would select a
    candle from inside the post-break move instead of the one that caused it.

    Returns (confirmed_breaks, {break_idx: confirmation_idx}).
    """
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
            # 1. the break must hold on a CLOSING basis
            if b.side == "bull" and closes[j] < level:
                break
            if b.side == "bear" and closes[j] > level:
                break

            # PERSISTENCE COUNTING. confirm_bars means N closed bars AFTER the
            # shift completes, not including the bar that completed it. The
            # earlier version counted the completing candle itself, so
            # confirm_bars=2 was really demanding one bar of persistence.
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
                        shift_at = j          # HL then HH: the shift is complete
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
                        shift_at = j          # LH then LL: the shift is complete
                        if need == 0:
                            done = j
                            break

        if done is not None:
            kept.append(b)
            at[b.idx] = done
    return kept, at


def find_setups(df_15m, p=None, calib_end=None):
    """Displacement/BOS -> OB or FVG POI, with liquidity sweep as context.

    A valid displacement BOS can create a tradeable POI on its own. A prior
    opposite-side liquidity sweep is preferred SMC context, but it is not a
    mandatory gate by default. This prevents the engine from going silent
    during clean displacement moves where price never produces the exact
    sweep+BOS sequence.

    If require_liquidity_sweep=True, the stricter sweep->BOS path is restored.
    """
    p = p or PARAMS
    df = poi.add_candle_metrics(df_15m)
    thr = _calibrate(df, p, calib_end)
    swings = poi.find_swings(df, p["swing_left"], p["swing_right"])
    bos = poi.find_bos(df, swings, body_threshold=thr, require_displacement=True)

    breaks = [b for b in bos if not b.is_sweep]
    sweeps = [b for b in bos if b.is_sweep]

    kept = []
    require_sweep = bool(p.get("require_liquidity_sweep", False))
    for b in breaks:
        want = "bear" if b.side == "bull" else "bull"
        swept = any(
            s.side == want and 0 < b.idx - s.idx <= p["sweep_window"]
            for s in sweeps
        )
        if (not require_sweep) or swept:
            kept.append(b)

    confirm_at = {}
    if p.get("require_structure_confirmation"):
        kept, confirm_at = _confirm_structure(df, kept, swings, p)

    use_ob = "ob" in p.get("poi_sources", ["ob"])
    use_fvg = "fvg" in p.get("poi_sources", ["ob"])
    strict_overlap = bool(p.get("require_ob_fvg_overlap", False))
    if strict_overlap:
        # FVG is never a POI on its own here; it only upgrades an order block.
        use_ob, use_fvg = True, False

    obs = poi.find_order_blocks(
        df, kept,
        lookback=p.get("ob_lookback", 30),
        require_sweep=p.get("require_ob_sweep", True),
        require_imbalance=p.get("require_ob_imbalance", True),
        imbalance_window=p.get("imbalance_window", 3))

    # STRICT SMC MODE (Option A): every tradeable POI must originate from
    # a displacement BOS that passed the configured structure confirmation.
    # Early displacement candidates are deliberately disabled here because
    # they have no confirmed BOS lineage and would bypass the acceptance gate.
    # The legacy flag remains readable for compatibility, but cannot override
    # strict mode while structure confirmation is required.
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
        # Preserve early FVGs when OB is disabled; the old clear deleted them.
        obs = [z for z in obs if z.kind != "ob"]

    # ── FVG AS A POI IN ITS OWN RIGHT ───────────────────────────────────
    # An FVG only qualifies when it was left BY the displacement leg that
    # broke structure: same side, formed at or before the break, and inside
    # the lookback window. A gap that merely happens to sit nearby is not a
    # point of interest, it is a coincidence — which is exactly what the
    # lineage audit found when it reported fvg_from_displacement_leg at zero.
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
                # the gap becomes tradeable only once the break confirmed it
                f.confirmed_idx = max(f.confirmed_idx, ev.idx)
                f.meta["from_break_idx"] = ev.idx
                obs.append(f)
                claimed.add(("fvg", f.formed_idx))
                break

    obs.sort(key=lambda z: z.confirmed_idx)

    ts = _ts(df["ts"]).to_numpy()
    bar = pd.Timedelta(minutes=TF_MINUTES[p.get("tf", "15m")])

    # ORDER MATTERS. Structure confirmation is applied BEFORE the mitigation
    # replay, not after.
    #
    # update_zones() guards with `z.confirmed_idx > i: continue`, which is
    # correct only if confirmed_idx is already final. Running the replay first
    # judged zones from their BREAK bar, then confirmation pushed confirmed_idx
    # forward by up to confirm_max_wait bars. Zones ended up carrying dead_ts
    # EARLIER than confirmed_ts: dead before they were born, never tradeable
    # at any instant.
    #
    # The lookup key is the BREAK index, because that is how _confirm_structure
    # keys its map. Order blocks carry confirmed_idx == break idx and match
    # directly, but an FVG POI sets confirmed_idx = max(own, break) and can end
    # up ABOVE the break bar, missing the lookup and skipping the confirmation
    # delay entirely — two POI paths under different rules, which makes any A/B
    # between them meaningless. from_break_idx is recorded when the FVG is
    # adopted, so it is used when present.
    if confirm_at:
        for z in obs:
            key = z.meta.get("from_break_idx", z.confirmed_idx)
            c = confirm_at.get(key)
            if c is not None and c > z.confirmed_idx:
                z.confirmed_idx = c
        obs.sort(key=lambda z: z.confirmed_idx)

    for i in range(len(df)):
        poi.update_zones(obs, df, i, p.get("kill_on", "full"))

    # ── RETEST DETECTION ────────────────────────────────────────────────
    # For each zone, the first bar AT OR AFTER its confirmation where price
    # trades back into the zone. Scanned forward bar by bar from the
    # confirmation bar, so it can never see a return that has not happened.
    retest_idx = {}
    if p.get("require_retest"):
        hi_a = df["high"].to_numpy()
        lo_a = df["low"].to_numpy()
        wait = int(p.get("retest_max_wait", 9))
        depth = float(p.get("retest_depth", 0.0))
        for z in obs:
            span = z.top - z.bottom
            # depth 0 = the near edge of the zone; higher values demand
            # deeper penetration. A retest must overlap the actual zone,
            # not merely gap completely through it.
            edge = (z.top - span * depth) if z.side == "bull" \
                else (z.bottom + span * depth)
            last = min(z.confirmed_idx + wait, len(df) - 1)
            # A zone invalidated on bar d cannot be retested on/after d.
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
        # Confluence is only credited when the FVG belongs to the SAME BOS
        # event as this OB. A nearby/unrelated gap must not upgrade an OB.
        if z.kind == "ob" and strict_overlap:
            has_fvg = _ob_has_overlapping_fvg(z, fvgs)
            if not has_fvg:
                continue          # OB without an overlapping FVG is not a setup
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
        # Canonical execution edge: BUY at POI bottom, SELL at POI top.
        mode = p.get("ob_entry_mode", "zone_edge")
        entry = z.entry_at(mode)
        stop = z.stop_at(p.get("stop_buffer_frac", 0.30))
        # NOT clamped to len(df)-1. Clamping expired every setup near the end
        # of the frame early: the last 15M bar closes up to 15 minutes before
        # the last 5M bar, so a fresh setup could be reported expired on the
        # very bar being judged. Expiry is max_age bars after confirmation,
        # whether or not the data reaches that far.
        setups.append(Setup(
            ts=pd.Timestamp(ts[z.formed_idx]),
            side=z.side,
            zone_top=z.top, zone_bottom=z.bottom,
            ote_low=entry, ote_high=entry,
            entry_level=entry, entry_mode=mode,
            stop_level=stop,
            swept=bool(z.meta.get("swept_previous")),
            imbalance=bool(z.meta.get("imbalance")),
            # confirmed only once the 15M candle that broke structure CLOSED
            confirmed_ts=pd.Timestamp(ts[z.confirmed_idx]) + bar,
            armed_ts=pd.Timestamp(ts[z.confirmed_idx]) + bar,
            expires_ts=(pd.Timestamp(ts[z.confirmed_idx])
                        + bar * (1 + int(p["max_age"]))),
            has_fvg=has_fvg,
            poi_quality=("FVG" if z.kind == "fvg"
                         else "OB+FVG" if has_fvg else "OB"),
            retest_ts=(pd.Timestamp(ts[retest_idx[id(z)]]) + bar
                       if id(z) in retest_idx else None),
            state=("RETESTED" if id(z) in retest_idx
                   else "WAITING_FOR_RETEST" if p.get("require_retest")
                   else "READY"),
            dead_ts=(pd.Timestamp(ts[z.dead_idx]) + bar
                     if z.dead_idx is not None else None),
        ))
    setups.sort(key=lambda s: s.confirmed_ts)
    # report the latest usable threshold value, not the whole series
    last = pd.Series(thr).dropna()
    return setups, (float(last.iat[-1]) if len(last) else float("nan"))


def active_setups_at(setups, ts, side=None):
    """Setups already confirmed and not yet expired at this instant."""
    out = []
    for s in setups:
        if s.confirmed_ts > ts or s.expires_ts < ts:
            continue
        if s.dead_ts is not None and s.dead_ts < ts:
            continue
        # a POI that has not been retested is not tradeable. This is the whole
        # point of the retest architecture: the setup is defined once and then
        # followed until price returns, expires or is invalidated.
        if s.state == "WAITING_FOR_RETEST":
            continue
        if s.retest_ts is not None and s.retest_ts > ts:
            continue
        if side and s.side != side:
            continue
        out.append(s)

    # Prefer the FRESHEST confirmed setup.  The previous implementation
    # returned setups in creation order, so decide() and app.py could select
    # an older live zone while a newer valid 15M setup was already available.
    # That makes the planned entry stale even though a newer setup exists.
    # This changes selection only; it does not loosen any SMC gate.
    out.sort(key=lambda s: (s.confirmed_ts, s.retest_ts or s.confirmed_ts),
             reverse=True)
    return out


# ---------------------------------------------------------------------------
# Zone report (new code; everything above is the engine's own detection)
# ---------------------------------------------------------------------------
KIND_RANK = {"OB+FVG": 0, "OB": 1, "FVG": 2}


def detect_zones(df, symbol, timeframe, p=None, keep_inactive=5, near_pct=0.5):
    """Detect OB / FVG / OB+FVG zones on one frame with timeframe-specific rules."""
    
    p = {**(p or PARAMS), "tf": timeframe}
    if df is None or len(df) < 60:
        return []
    if timeframe not in TF_MINUTES:
        raise ValueError(f"Unsupported timeframe: {timeframe}")
    
    setups, _ = find_setups(df, p)
    bar = pd.Timedelta(minutes=TF_MINUTES[timeframe])
    asof = _ts(df["ts"]).iat[-1] + bar
    price = float(df["close"].iat[-1])
    
    if not np.isfinite(price) or price <= 0:
        return []
    if not np.isfinite(float(near_pct)) or near_pct < 0:
        raise ValueError("near_pct must be a finite, non-negative percentage")

    rows = []
    for s in setups:
        if s.confirmed_ts > asof:
            continue
            
        top, bottom = float(s.zone_top), float(s.zone_bottom)
        if not (np.isfinite(top) and np.isfinite(bottom)):
            continue
            
        if top < bottom:
            top, bottom = bottom, top
            
        bull = (s.side == "bull")
        passed = (price > top) if bull else (price < bottom)

        if s.dead_ts is not None and s.dead_ts <= asof:
            status = "MITIGATED"
        elif s.expires_ts < asof:
            status = "EXPIRED"
        elif passed:
            status = "PASSED"
        else:
            status = "ACTIVE"
            
        inside = bottom <= price <= top
        dist = 0.0 if inside else min(abs(price - top), abs(price - bottom)) / price * 100.0
        
        # Timeframe-specific validation
        validation_result = validate_timeframe_rules(timeframe, s, price, df)
        
        rows.append({
            "symbol": symbol, "timeframe": timeframe,
            "kind": s.poi_quality,
            "direction": "BULLISH" if s.side == "bull" else "BEARISH",
            "zone_high": top, "zone_low": bottom,
            "entry": float(s.entry_level), "stop": float(s.stop_level),
            "price": price,
            "in_zone": bool(inside),
            "near": bool(inside or dist <= near_pct),
            "distance_pct": round(dist, 3),
            "formed_at": str(s.ts),
            "confirmed_at": str(s.confirmed_ts),
            "expires_at": str(s.expires_ts),
            "age_bars": int((asof - s.confirmed_ts) / bar),
            "retested": s.retest_ts is not None,
            "has_fvg": bool(s.has_fvg),
            "swept": bool(s.swept),
            "status": status,
            # New fields for Professional Workflow
            "tf_validation": validation_result["valid"],
            "tf_message": validation_result["message"],
            "structure_confirmed": validation_result["structure_confirmed"],
            "retest_confirmed": validation_result["retest_confirmed"],
        })

    active = [r for r in rows if r["status"] == "ACTIVE"]
    rest = sorted((r for r in rows if r["status"] != "ACTIVE"),
                  key=lambda r: r["confirmed_at"], reverse=True)[:keep_inactive]
    active.sort(key=lambda r: (KIND_RANK[r["kind"]], r["distance_pct"]))
    return active + rest


def validate_timeframe_rules(timeframe, setup, current_price, df):
    """
    Rules थोडे लवचिक (Flexible) केले आहेत जेणेकरून जास्त सिग्नल्स मिळतील.
    """
    result = {
        "valid": True,
        "message": "Valid Setup",
        "structure_confirmed": True, # Default True करतोय
        "retest_confirmed": True     # Default True करतोय
    }
    
    if timeframe == "15m":
        # आता Liquidity Sweep आणि FVG अनिवार्य नाहीत, फक्त 'Preference' आहेत.
        # जर Sweep नसेल तरी झोन Valid मानूया.
        if not setup.swept:
            result["message"] = "No Sweep (Weak Signal)" 
            # result["valid"] = False  <-- हे कमेंट केले आहे
        
        # जर FVG नसेल तरी OB सिंगल झोन म्हणून काम करेल.
        if not setup.has_fvg:
            result["message"] = "Pure OB (No FVG)"
            # result["valid"] = False <-- हे कमेंट केले आहे
            
    elif timeframe == "5m":
        # 5M साठी Structure Confirmation चेक करूया, पण खूप स्ट्रिक्ट नाही.
        direction = "bull" if setup.side == "bull" else "bear"
        structure_confirmed = check_structure_confirmation(df, direction)
        result["structure_confirmed"] = structure_confirmed
        
        # Retest चेक
        entry_level = float(setup.entry_level)
        retest_confirmed = check_retest_confirmation(df, entry_level, direction)
        result["retest_confirmed"] = retest_confirmed
        
        # जर Structure किंवा Retest नसेल, तरीही आपण 'PLANNED' स्टेटस देऊ शकतो.
        # पण 'READY' साठी हे लागतील.
        if not structure_confirmed:
             result["message"] = "Waiting for Structure Break"
        elif not retest_confirmed:
             result["message"] = "Waiting for Retest"

    return result
            
    elif timeframe == "5m":
        # 5M: Check Structure Confirmation and Retest
        direction = "bull" if setup.side == "bull" else "bear"
        
        # Structure Confirmation (CHoCH/MSS)
        structure_confirmed = check_structure_confirmation(df, direction)
        result["structure_confirmed"] = structure_confirmed
        
        # Retest Check
        entry_level = float(setup.entry_level)
        retest_confirmed = check_retest_confirmation(df, entry_level, direction)
        result["retest_confirmed"] = retest_confirmed
        
        if not structure_confirmed:
            result["valid"] = False
            result["message"] = "Structure confirmation missing"
        elif not retest_confirmed:
            result["valid"] = False
            result["message"] = "Retest confirmation missing"
    
    return result


def check_structure_confirmation(df, direction):
    """Check for CHoCH/MSS on 5M timeframe"""
    try:
        if len(df) < 5:
            return False
            
        last_candles = df.tail(5)
        
        if direction == "bull":
            # Bullish CHoCH: Last candle breaks previous high
            return last_candles['close'].iloc[-1] > last_candles['high'].iloc[-2]
        else:
            # Bearish CHoCH: Last candle breaks previous low
            return last_candles['close'].iloc[-1] < last_candles['low'].iloc[-2]
            
    except Exception:
        return False


def check_retest_confirmation(df, entry_level, direction):
    """Check if price has retested the zone"""
    try:
        last_candles = df.tail(3)
        
        if direction == "bull":
            # Price touched below entry level
            return min(last_candles['low']) <= entry_level
        else:
            # Price touched above entry level
            return max(last_candles['high']) >= entry_level
            
    except Exception:
        return False
