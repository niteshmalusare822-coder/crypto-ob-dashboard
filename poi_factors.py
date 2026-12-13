"""
poi_factors.py
==============
Mechanizable rules extracted from SMC/ICT source material (NotebookLM pass).

Design rules followed here:

1. NO HARDCODED THRESHOLDS. Every number the sources gave (2x body, 0.705 OTE,
   0.5 equilibrium) is a *parameter with a default*, not a constant.

2. NO LOOK-AHEAD. Every zone carries `confirmed_idx` = the first bar at whose
   CLOSE the zone is knowable. Backtests must call zones_active_at(zones, i).

3. ONE FACTOR AT A TIME. Each detector is independent and returns plain data.

CHANGE LOG
----------
v2  find_bos(): a swept level fired one event per subsequent bar instead of
    one event total, because `last_high` was never cleared on the sweep
    branch. On a trending series that inflated sample counts roughly 4x and
    every downstream statistic with them. Fixed with high_swept/low_swept
    flags. A level is now also consumed when price closes beyond it but the
    displacement filter rejects the break, otherwise the same repeat firing
    came back through the other branch.

Expected DataFrame columns: open, high, low, close, volume (lowercase).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional
import math

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Candle metrics
# ---------------------------------------------------------------------------


def add_candle_metrics(df: pd.DataFrame, median_window: int = 100) -> pd.DataFrame:
    """Attach body/wick metrics used by every downstream rule."""
    out = df.copy()

    body = (out["close"] - out["open"]).abs()
    rng = (out["high"] - out["low"]).replace(0.0, np.nan)

    out["body"] = body
    out["body_dominance"] = (body / rng).fillna(0.0)

    prev_body = body.shift(1).replace(0.0, np.nan)
    out["body_vs_prev"] = (body / prev_body).fillna(0.0)

    # shift(1) so the median window never includes the current bar
    med = body.shift(1).rolling(median_window, min_periods=20).median()
    out["body_vs_median"] = (body / med.replace(0.0, np.nan)).fillna(0.0)

    upper = out["high"] - out[["open", "close"]].max(axis=1)
    lower = out[["open", "close"]].min(axis=1) - out["low"]
    out["upper_wick_ratio"] = (upper / rng).fillna(0.0)
    out["lower_wick_ratio"] = (lower / rng).fillna(0.0)

    out["is_bull"] = out["close"] > out["open"]
    out["is_bear"] = out["close"] < out["open"]
    return out


def rolling_body_threshold(df, window=500, target_pct=0.85, metric="body_vs_median"):
    """Per-bar displacement threshold from a TRAILING window, shifted by one.

    This replaces the single calibrate-once-per-run threshold. That approach
    could not be made parity-safe: a backtest calibrating on its in-sample
    slice and a live scan calibrating on its whole frame will always produce
    different numbers, so the same candle could qualify in one and not the
    other. Fixed splits move the problem around; they do not remove it.

    A trailing rolling quantile removes it. At any bar t the threshold is
    derived from the `window` bars strictly BEFORE t, which is causal by
    construction and identical whether those bars arrive live or from history.

    Returns a Series aligned to df, NaN until the window fills.
    """
    if metric not in df.columns:
        df = add_candle_metrics(df)
    vals = df[metric].replace([np.inf, -np.inf], np.nan)
    vals = vals.where(vals > 0)
    # shift(1) so the current bar never contributes to the bar it is judged by
    return vals.shift(1).rolling(window, min_periods=100).quantile(target_pct)


def calibrate_body_threshold(
    df: pd.DataFrame,
    target_pct: float = 0.85,
    metric: str = "body_vs_median",
) -> float:
    """Replace the hardcoded 2x rule with a data-derived threshold.

    Run it on a training slice only. Never on the slice you report results on.
    """
    if metric not in df.columns:
        df = add_candle_metrics(df)
    vals = df[metric].replace([np.inf, -np.inf], np.nan).dropna()
    vals = vals[vals > 0]
    if len(vals) < 100:
        return 2.0  # fall back to the literal source value
    return float(np.quantile(vals, target_pct))


def _as_array(threshold, n):
    """Accept a scalar threshold or a per-bar Series/array. NaN (window not yet
    full) becomes +inf so nothing qualifies rather than everything."""
    if np.isscalar(threshold):
        return np.full(n, float(threshold))
    arr = np.asarray(threshold, dtype=float)
    if arr.shape[0] != n:
        raise ValueError(f"threshold length {arr.shape[0]} != {n} bars")
    return np.where(np.isfinite(arr), arr, np.inf)


# ---------------------------------------------------------------------------
# Swings
# ---------------------------------------------------------------------------


@dataclass
class Swing:
    idx: int
    price: float
    kind: str  # 'high' | 'low'
    confirmed_idx: int  # idx + right


def find_swings(df: pd.DataFrame, left: int = 1, right: int = 1) -> list[Swing]:
    """Fractal swings. left/right are sweep parameters."""
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    n = len(df)
    swings: list[Swing] = []

    for i in range(left, n - right):
        h = highs[i]
        if h > highs[i - left: i].max() and h > highs[i + 1: i + right + 1].max():
            swings.append(Swing(i, float(h), "high", i + right))

        lo = lows[i]
        if lo < lows[i - left: i].min() and lo < lows[i + 1: i + right + 1].min():
            swings.append(Swing(i, float(lo), "low", i + right))

    swings.sort(key=lambda s: s.confirmed_idx)
    return swings 

def find_equal_levels(
    swings: list[Swing],
    kind: str,
    tolerance: float,
    tolerance_mode: str = "pct",
    max_gap_bars: int = 100,
) -> list[tuple[Swing, Swing]]:
    """Equal highs / equal lows. tolerance is a required sweep parameter."""
    pool = [s for s in swings if s.kind == kind]
    pairs: list[tuple[Swing, Swing]] = []
    for a, b in zip(pool, pool[1:]):
        if b.idx - a.idx > max_gap_bars:
            continue
        denom = a.price if tolerance_mode == "pct" else 1.0
        if abs(b.price - a.price) / abs(denom) <= tolerance:
            pairs.append((a, b))
    return pairs


# ---------------------------------------------------------------------------
# Break of structure
# ---------------------------------------------------------------------------


@dataclass
class BOS:
    idx: int
    side: str  # 'bull' | 'bear'
    level: float
    swing_idx: int
    body_vs_median: float
    is_sweep: bool  # wick beyond, no body close beyond


def find_bos(
    df: pd.DataFrame,
    swings: list[Swing],
    body_threshold: float = 2.0,
    max_wick_ratio: float = 0.5,
    require_displacement: bool = True,
) -> list[BOS]:
    """Body close beyond a confirmed swing = BOS. Wick only = sweep.

    v2 FIX. Each swing level now produces at most one sweep event and at most
    one break event, and is retired the moment either resolves it. Previously
    the sweep branch left `last_high` in place, so every subsequent bar that
    poked above the same level emitted another BOS. In a trend that is dozens
    of duplicate events off a single level.
    """
    if "body_vs_median" not in df.columns:
        df = add_candle_metrics(df)

    closes = df["close"].to_numpy()
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    bvm = df["body_vs_median"].to_numpy()
    uw = df["upper_wick_ratio"].to_numpy()
    lw = df["lower_wick_ratio"].to_numpy()
    n = len(df)

    thr = _as_array(body_threshold, n)

    events: list[BOS] = []
    last_high: Optional[Swing] = None
    last_low: Optional[Swing] = None
    high_swept = False
    low_swept = False
    ptr = 0

    for i in range(n):
        # promote only swings already confirmed at or before this bar
        while ptr < len(swings) and swings[ptr].confirmed_idx <= i:
            s = swings[ptr]
            if s.kind == "high":
                last_high, high_swept = s, False
            else:
                last_low, low_swept = s, False
            ptr += 1

        if last_high is not None and highs[i] > last_high.price:
            broke = closes[i] > last_high.price
            if broke:
                body_ok = (not require_displacement) or bvm[i] >= thr[i]
                wick_ok = uw[i] <= max_wick_ratio
                if body_ok and wick_ok:
                    events.append(
                        BOS(i, "bull", last_high.price, last_high.idx, float(bvm[i]), False)
                    )
                # consumed either way: the level is gone once price closes past it
                last_high = None
            elif not high_swept:
                events.append(
                    BOS(i, "bull", last_high.price, last_high.idx, float(bvm[i]), True)
                )
                high_swept = True

        if last_low is not None and lows[i] < last_low.price:
            broke = closes[i] < last_low.price
            if broke:
                body_ok = (not require_displacement) or bvm[i] >= thr[i]
                wick_ok = lw[i] <= max_wick_ratio
                if body_ok and wick_ok:
                    events.append(
                        BOS(i, "bear", last_low.price, last_low.idx, float(bvm[i]), False)
                    )
                last_low = None
            elif not low_swept:
                events.append(
                    BOS(i, "bear", last_low.price, last_low.idx, float(bvm[i]), True)
                )
                low_swept = True

    return events


# ---------------------------------------------------------------------------
# Zones: FVG, Order Block, Breaker
# ---------------------------------------------------------------------------


@dataclass
class Zone:
    kind: str  # 'fvg' | 'ob' | 'breaker'
    side: str  # 'bull' | 'bear'
    top: float
    bottom: float
    # full candle extremes, kept separately from the body so the stop can sit
    # beyond the wick no matter which entry mode is chosen
    wick_top: Optional[float] = None
    wick_bottom: Optional[float] = None
    body_top: Optional[float] = None
    body_bottom: Optional[float] = None
    formed_idx: int = 0
    confirmed_idx: int = 0  # first bar at whose close this zone is knowable
    tests: int = 0
    half_idx: Optional[int] = None
    dead_idx: Optional[int] = None
    meta: dict = field(default_factory=dict)

    @property
    def mid(self) -> float:
        return (self.top + self.bottom) / 2.0

    def entry_at(self, mode: str = "zone_edge") -> float:
        """Canonical POI edge entry used by live and backtest.

        BUY enters at the BOTTOM of the bullish OB/FVG.
        SELL enters at the TOP of the bearish OB/FVG.

        Legacy wick/body/50 modes remain accepted for compatibility, but the
        strategy default is the zone edge so Entry/SL/TP math is identical
        across live and backtest.
        """
        wt = self.wick_top if self.wick_top is not None else self.top
        wb = self.wick_bottom if self.wick_bottom is not None else self.bottom
        bt = self.body_top if self.body_top is not None else self.top
        bb = self.body_bottom if self.body_bottom is not None else self.bottom

        if mode in ("zone_edge", "edge", "bottom_top"):
            return self.bottom if self.side == "bull" else self.top
        if mode == "wick":
            return wt if self.side == "bull" else wb
        if mode == "body":
            return bt if self.side == "bull" else bb
        if mode in ("50", "50%", "mid"):
            return (wt + wb) / 2.0
        raise ValueError(f"unknown entry mode {mode!r}")

    def stop_at(self, buffer_frac: float = 0.0) -> float:
        """Place SL beyond the wick and enforce a minimum stop distance."""

        if not math.isfinite(buffer_frac) or buffer_frac < 0:
            raise ValueError("buffer_frac must be finite and non-negative")

        if self.side not in ("bull", "bear"):
            raise ValueError(f"Invalid setup side: {self.side}")

        wt = self.wick_top if self.wick_top is not None else self.top
        wb = self.wick_bottom if self.wick_bottom is not None else self.bottom

        if not math.isfinite(wt) or not math.isfinite(wb) or wt < wb:
            raise ValueError("Invalid wick boundaries")

        entry = float(self.entry_at("zone_edge"))

        if not math.isfinite(entry) or entry <= 0:
            raise ValueError("Entry must be finite and greater than zero")

        pad = (wt - wb) * buffer_frac

        raw_stop = (
            wb - pad
            if self.side == "bull"
            else wt + pad
        )

        min_stop_distance = entry * 0.0015  # 0.15%

        if self.side == "bull":
            # Keep SL beyond the lower wick and at least 0.15% from entry.
            stop = min(raw_stop, entry - min_stop_distance)
        else:
            # Keep SL beyond the upper wick and at least 0.15% from entry.
            stop = max(raw_stop, entry + min_stop_distance)

        return float(stop)

    def ote(self, low: float = 0.618, high: float = 0.79) -> tuple[float, float]:
        """OTE band inside the zone, measured from the entry-side edge."""
        depth = self.top - self.bottom
        if self.side == "bull":
            return (self.top - depth * high, self.top - depth * low)
        return (self.bottom + depth * low, self.bottom + depth * high)


def find_fvgs(
    df: pd.DataFrame,
    body_threshold: float = 2.0,
    require_displacement: bool = True,
    min_gap_frac: float = 0.0,
) -> list[Zone]:
    """Detect directional three-candle FVGs without look-ahead.

    Bullish: low[i] > high[i-2] AND the middle candle closes bullish.
    Bearish: high[i] < low[i-2] AND the middle candle closes bearish.

    The middle candle is the displacement/formation candle; the FVG becomes
    knowable only at the close of candle i (the third candle).
    """
    if not isinstance(df, pd.DataFrame):
        raise TypeError("df must be a pandas DataFrame")
    required = {"open", "high", "low", "close"}
    missing = required.difference(df.columns)
    if missing:
        raise ValueError(f"FVG detection missing columns: {sorted(missing)}")
    if not np.isfinite(min_gap_frac) or min_gap_frac < 0:
        raise ValueError("min_gap_frac must be finite and non-negative")
    if "body_vs_median" not in df.columns:
        df = add_candle_metrics(df)

    opens = df["open"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    bvm = df["body_vs_median"].to_numpy(dtype=float)
    rng = (highs - lows)
    thr = _as_array(body_threshold, len(df))
    zones: list[Zone] = []

    for i in range(2, len(df)):
        mid = i - 1
        # Reject malformed OHLC rows rather than constructing inverted zones.
        if not np.all(np.isfinite([opens[mid], closes[mid], highs[mid], lows[mid],
                                   highs[i - 2], lows[i - 2], highs[i], lows[i]])):
            continue
        if highs[mid] < max(opens[mid], closes[mid]) or lows[mid] > min(opens[mid], closes[mid]):
            continue
        if not (highs[mid] >= lows[mid] and highs[i - 2] >= lows[i - 2]
                and highs[i] >= lows[i]):
            continue
        if require_displacement and (not np.isfinite(bvm[mid]) or bvm[mid] < thr[mid]):
            continue

        mid_range = rng[mid]
        if mid_range <= 0:
            continue

        # Bullish FVG: bullish displacement candle + clean gap below it.
        bull_gap = lows[i] - highs[i - 2]
        if closes[mid] > opens[mid] and bull_gap > 0 \
                and bull_gap / mid_range >= min_gap_frac:
            zones.append(Zone(
                "fvg", "bull", float(lows[i]), float(highs[i - 2]),
                formed_idx=mid, confirmed_idx=i,
                meta={"displacement": float(bvm[mid]), "gap_size": float(bull_gap),
                      "direction_validated": True},
            ))

        # Bearish FVG: bearish displacement candle + clean gap above it.
        bear_gap = lows[i - 2] - highs[i]
        if closes[mid] < opens[mid] and bear_gap > 0 \
                and bear_gap / mid_range >= min_gap_frac:
            zones.append(Zone(
                "fvg", "bear", float(lows[i - 2]), float(highs[i]),
                formed_idx=mid, confirmed_idx=i,
                meta={"displacement": float(bvm[mid]), "gap_size": float(bear_gap),
                      "direction_validated": True},
            ))

    return zones


def find_displacement_pois(
    df: pd.DataFrame,
    body_threshold=2.0,
) -> list[Zone]:
    """Causal OB/FVG candidates armed at the completed displacement bar.

    No confirmed swing/BOS is required. At candle i close the displacement
    candle is fully known, so its immediately preceding opposite candle can
    be used as the OB and a three-candle gap ending at i can be used as FVG.
    """
    if "body_vs_median" not in df.columns:
        df = add_candle_metrics(df)
    o, c = df["open"].to_numpy(), df["close"].to_numpy()
    h, lo = df["high"].to_numpy(), df["low"].to_numpy()
    bvm, dom = df["body_vs_median"].to_numpy(), df["body_dominance"].to_numpy()
    n = len(df)
    thr = _as_array(body_threshold, n)
    zones = []

    for i in range(1, n):
        if not np.isfinite(bvm[i]) or bvm[i] < thr[i]:
            continue
        side = "bull" if c[i] > o[i] else "bear" if c[i] < o[i] else None
        if side is None:
            continue
        j = i - 1
        opposite = (side == "bull" and c[j] < o[j]) or (side == "bear" and c[j] > o[j])
        if opposite:
            wt, wb = float(h[j]), float(lo[j])
            bt, bb = float(max(o[j], c[j])), float(min(o[j], c[j]))
            top, bottom = (bt, bb) if dom[j] >= 0.6 else (wt, wb)
            zones.append(Zone(
                "ob", side, top, bottom,
                wick_top=wt, wick_bottom=wb, body_top=bt, body_bottom=bb,
                formed_idx=j, confirmed_idx=i,
                meta={"early_displacement": True, "displacement_idx": i,
                      "displacement": float(bvm[i])},
            ))

    if n >= 3:
        for i in range(2, n):
            mid = i - 1
            if not np.isfinite(bvm[mid]) or bvm[mid] < thr[mid]:
                continue
            if not np.all(np.isfinite([o[mid], c[mid], h[mid], lo[mid],
                                       h[i - 2], lo[i - 2], h[i], lo[i]])):
                continue
            mid_range = h[mid] - lo[mid]
            if mid_range <= 0:
                continue

            bull_gap = lo[i] - h[i - 2]
            if c[mid] > o[mid] and bull_gap > 0:
                zones.append(Zone(
                    "fvg", "bull", float(lo[i]), float(h[i - 2]),
                    formed_idx=mid, confirmed_idx=i,
                    meta={"early_displacement": True, "displacement_idx": mid,
                          "displacement": float(bvm[mid]), "gap_size": float(bull_gap),
                          "direction_validated": True},
                ))

            bear_gap = lo[i - 2] - h[i]
            if c[mid] < o[mid] and bear_gap > 0:
                zones.append(Zone(
                    "fvg", "bear", float(lo[i - 2]), float(h[i]),
                    formed_idx=mid, confirmed_idx=i,
                    meta={"early_displacement": True, "displacement_idx": mid,
                          "displacement": float(bvm[mid]), "gap_size": float(bear_gap),
                          "direction_validated": True},
                ))
    return zones


def find_order_blocks(
    df: pd.DataFrame,
    bos_events: list[BOS],
    lookback: int = 30,
    body_dominance_cut: float = 0.6,
    require_sweep: bool = True,
    require_imbalance: bool = True,
    imbalance_window: int = 3,
    min_gap_frac: float = 0.0,
) -> list[Zone]:
    """Find the last opposite-colour candle before a confirmed displacement BOS.

    The bullish OB is the last bearish candle; the bearish OB is the last
    bullish candle. Sweep and adjacent-imbalance requirements remain explicit
    policy gates. Metadata records whether those properties were actually
    observed, regardless of whether a gate was enabled.
    """
    required = {"open", "high", "low", "close"}
    missing = required.difference(df.columns)
    if missing:
        raise ValueError(f"OB detection missing columns: {sorted(missing)}")
    if lookback < 1 or imbalance_window < 2:
        raise ValueError("lookback must be >= 1 and imbalance_window must be >= 2")
    if not np.isfinite(min_gap_frac) or min_gap_frac < 0:
        raise ValueError("min_gap_frac must be finite and non-negative")
    if "body_dominance" not in df.columns:
        df = add_candle_metrics(df)

    o = df["open"].to_numpy(dtype=float)
    c = df["close"].to_numpy(dtype=float)
    h = df["high"].to_numpy(dtype=float)
    lo = df["low"].to_numpy(dtype=float)
    dom = df["body_dominance"].to_numpy(dtype=float)
    n = len(df)

    zones: list[Zone] = []
    for ev in bos_events:
        if ev.is_sweep or ev.side not in ("bull", "bear") or not (0 < ev.idx < n):
            continue
        start_i = max(1, ev.idx - int(lookback))
        want_bear = ev.side == "bull"

        found = None
        for j in range(ev.idx - 1, start_i - 1, -1):
            if not np.all(np.isfinite([o[j], c[j], h[j], lo[j], lo[j - 1], h[j - 1]])):
                continue
            is_bear, is_bull = c[j] < o[j], c[j] > o[j]
            if want_bear and not is_bear:
                continue
            if not want_bear and not is_bull:
                continue

            # Sweep is measured against the immediately preceding candle.
            swept_previous = (lo[j] < lo[j - 1]) if want_bear else (h[j] > h[j - 1])
            if require_sweep and not swept_previous:
                continue
            found = j
            break

        if found is None:
            continue

        swept_previous = (lo[found] < lo[found - 1]) if want_bear \
            else (h[found] > h[found - 1])

        # Measure adjacent imbalance even when the policy gate is disabled;
        # the gate controls acceptance, not the truth of the metadata.
        gap_ok, gap_size = False, 0.0
        last = min(found + int(imbalance_window), ev.idx, n - 1)
        for k in range(found + 2, last + 1):
            if not np.all(np.isfinite([h[found], lo[found], lo[k], h[k]])):
                continue
            gap = (lo[k] - h[found]) if want_bear else (lo[found] - h[k])
            if gap <= 0:
                continue
            block_range = max(h[found] - lo[found], 1e-12)
            if gap / block_range >= min_gap_frac:
                gap_ok, gap_size = True, float(gap)
                break
        if require_imbalance and not gap_ok:
            continue

        wick_top, wick_bottom = float(h[found]), float(lo[found])
        body_top = float(max(o[found], c[found]))
        body_bottom = float(min(o[found], c[found]))
        if dom[found] >= body_dominance_cut:
            top, bottom = body_top, body_bottom
        else:
            top, bottom = wick_top, wick_bottom

        zones.append(Zone(
            "ob", ev.side, top, bottom,
            wick_top=wick_top, wick_bottom=wick_bottom,
            body_top=body_top, body_bottom=body_bottom,
            formed_idx=found, confirmed_idx=ev.idx,
            meta={"bos_idx": ev.idx, "displacement": ev.body_vs_median,
                  "swept_previous": bool(swept_previous),
                  "imbalance": bool(gap_ok), "gap_size": gap_size,
                  "body_dominant": bool(dom[found] >= body_dominance_cut)},
        ))
    return zones


def update_zones(zones: list[Zone], df: pd.DataFrame, i: int, kill_on: str = "full") -> None:
    """Streaming mitigation update. Call once per bar, in order, never vectorised."""
    hi = float(df["high"].iat[i])
    lo = float(df["low"].iat[i])

    for z in zones:
        if z.dead_idx is not None or z.confirmed_idx > i:
            continue
        if hi < z.bottom or lo > z.top:
            continue

        z.tests += 1
        if z.half_idx is None:
            if (z.side == "bull" and lo <= z.mid) or (z.side == "bear" and hi >= z.mid):
                z.half_idx = i

        if kill_on == "touch":
            z.dead_idx = i
        elif kill_on == "half" and z.half_idx is not None:
            z.dead_idx = i
        elif kill_on == "full":
            if (z.side == "bull" and lo <= z.bottom) or (z.side == "bear" and hi >= z.top):
                z.dead_idx = i


def zones_active_at(zones: list[Zone], i: int, max_tests: Optional[int] = 1,
                    max_age: Optional[int] = None) -> list[Zone]:
    """The only safe way to read zones inside a backtest loop."""
    out = []
    for z in zones:
        if z.confirmed_idx > i:
            continue
        if z.dead_idx is not None and z.dead_idx < i:
            continue
        if max_tests is not None and z.tests > max_tests:
            continue
        if max_age is not None and (i - z.confirmed_idx) > max_age:
            continue
        out.append(z)
    return out


# ---------------------------------------------------------------------------
# Confluence
# ---------------------------------------------------------------------------


def equilibrium(swing_low: float, swing_high: float) -> float:
    """The 0.5 premium/discount divider. The only number all sources shared."""
    return (swing_low + swing_high) / 2.0


def dragon_fruit(ob: Zone, fvg: Zone, max_gap_frac: float = 0.1) -> bool:
    """OB and FVG touching or overlapping - the sources' highest-rated entry."""
    if ob.side != fvg.side:
        return False
    height = max(ob.top - ob.bottom, 1e-12)
    if fvg.bottom <= ob.top and fvg.top >= ob.bottom:
        return True
    gap = min(abs(fvg.bottom - ob.top), abs(ob.bottom - fvg.top))
    return gap / height <= max_gap_frac


def confluence_score(flags: dict[str, bool], weights: Optional[dict[str, float]] = None) -> float:
    """Normalised 0-1 score over the source checklist."""
    keys = ["displacement", "fvg", "order_block", "sweep_before",
            "discount_premium", "htf_aligned", "key_level"]
    w = weights or {k: 1.0 for k in keys}
    total = sum(w.get(k, 1.0) for k in keys)
    hit = sum(w.get(k, 1.0) for k in keys if flags.get(k, False))
    return hit / total if total else 0.0


# ---------------------------------------------------------------------------
# Sweep grid derived directly from source contradictions
# ---------------------------------------------------------------------------

SOURCE_CONTRADICTION_GRID = {
    "entry_mode": ["limit_mid", "limit_ote", "confirm_close"],
    "target_mode": ["fixed_r", "next_liquidity"],
    "target_r": [1.5, 2.0, 3.0],
    "stop_mode": ["zone_edge", "nearest_wick", "deep_swing"],
    "max_tests": [1, 2, None],
    "body_pct": [0.70, 0.80, 0.85, 0.90],
    "require_displacement": [True, False],
}
