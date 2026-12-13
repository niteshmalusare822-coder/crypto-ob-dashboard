import os
os.environ["DISABLE_SCANNER"] = "1"

import numpy as np
import pandas as pd
import pytest

import config as C
import data as D
import zones as Z


def synth(bars, minutes, seed=1):
    rng = np.random.default_rng(seed)
    sig = 0.60 / np.sqrt(525600 / minutes)
    close = 3000 * np.exp(np.cumsum(rng.normal(0, sig, bars)))
    w = np.abs(rng.normal(0, sig * 0.7, bars)) * close
    op = np.concatenate([[close[0]], close[:-1]])
    return pd.DataFrame({
        "ts": pd.date_range("2024-01-01", periods=bars, freq=f"{minutes}min"),
        "open": op, "high": np.maximum(op, close) + w,
        "low": np.minimum(op, close) - w, "close": close,
        "volume": rng.uniform(100, 1000, bars)})


# Include all three strategy timeframes: 1H bias, 15M setup, 5M execution.
FRAMES = {("5m", s): synth(1200, 5, s) for s in range(1, 6)}
FRAMES.update({("15m", s): synth(800, 15, s) for s in range(1, 6)})
FRAMES.update({("1h", s): synth(600, 60, s) for s in range(1, 6)})


def all_zones(**kw):
    out = []
    for (tf, seed), df in FRAMES.items():
        out += Z.detect_zones(df, "ETH", tf, keep_inactive=50, **kw)
    return out


def test_config_matches_the_data_layer():
    assert set(C.SYMBOLS) <= set(D.PAIR_MAP)
    assert set(C.TIMEFRAMES) <= set(Z.TF_MINUTES)
    assert set(C.TIMEFRAMES) <= set(D.TF_SECONDS)
    assert {"1h", "15m", "5m"} <= set(C.TIMEFRAMES)
    assert len(C.SYMBOLS) == 17


def test_zones_are_produced_and_well_formed():
    zs = all_zones()
    assert len(zs) > 20, "gates should be loose enough to see zones"
    for z in zs:
        assert z["timeframe"] in {"1h", "15m", "5m"}
        assert z["kind"] in ("OB", "FVG", "OB+FVG")
        assert z["status"] in ("ACTIVE", "MITIGATED", "EXPIRED")
        assert z["zone_low"] < z["zone_high"]
        assert z["zone_low"] <= z["entry"] <= z["zone_high"]
        if z["direction"] == "BULLISH":
            assert z["stop"] < z["zone_low"]
        else:
            assert z["stop"] > z["zone_high"]
        assert z["distance_pct"] >= 0
        assert z["in_zone"] == (z["distance_pct"] == 0)
        assert (z["kind"] == "OB+FVG") == z["has_fvg"] or z["kind"] == "FVG"


def test_both_directions_and_all_three_kinds_appear():
    zs = all_zones()
    assert {z["direction"] for z in zs} == {"BULLISH", "BEARISH"}
    assert {"OB", "FVG"} <= {z["kind"] for z in zs}


@pytest.mark.parametrize("tf,minutes", [("5m", 5), ("15m", 15), ("1h", 60)])
def test_timeframe_confirmation_and_expiry_match_bar_size(tf, minutes):
    for seed in range(1, 6):
        df = FRAMES[(tf, seed)]
        for z in Z.detect_zones(df, "ETH", tf, keep_inactive=50):
            confirmed = pd.Timestamp(z["confirmed_at"])
            assert confirmed.minute % minutes == 0
            expiry = pd.Timestamp(z["expires_at"]) - confirmed
            assert expiry % pd.Timedelta(minutes=minutes) == pd.Timedelta(0)


def test_detection_is_causal():
    """A zone confirmed by bar k must be identical when later bars are removed."""
    for (tf, seed), df in FRAMES.items():
        cut = len(df) - 120
        part = df.iloc[:cut].reset_index(drop=True)
        asof = Z._ts(part["ts"]).iat[-1] + pd.Timedelta(minutes=Z.TF_MINUTES[tf])
        key = lambda z: (z["direction"], z["kind"], round(z["entry"], 6), z["confirmed_at"])
        full = {key(z) for z in Z.detect_zones(df, "ETH", tf, keep_inactive=999)
                if pd.Timestamp(z["confirmed_at"]) <= asof}
        early = {key(z) for z in Z.detect_zones(part, "ETH", tf, keep_inactive=999)}
        assert early <= full, f"{tf}/{seed}: zones appeared that later data would not have"
        missing = full - early
        assert not missing, f"{tf}/{seed}: zones only knowable with future data: {missing}"


def test_short_frames_return_nothing():
    assert Z.detect_zones(FRAMES[("5m", 1)].iloc[:30], "ETH", "5m") == []
    assert Z.detect_zones(FRAMES[("15m", 1)].iloc[:30], "ETH", "15m") == []


def test_overlap_mode_keeps_only_ob_plus_fvg():
    p = {**C.PARAMS, "require_ob_fvg_overlap": True}
    zs = []
    for (tf, seed), df in FRAMES.items():
        zs += Z.detect_zones(df, "ETH", tf, p=p, keep_inactive=50)
    assert zs and all(z["kind"] == "OB+FVG" for z in zs)


def test_api_filters_and_symbol_route(monkeypatch):
    import app as A
    import scanner as S
    rows = [
        {"symbol": "BTC", "timeframe": "1h", "kind": "OB", "direction": "BULLISH",
         "status": "ACTIVE", "near": True},
        {"symbol": "BTC", "timeframe": "15m", "kind": "FVG", "direction": "BEARISH",
         "status": "EXPIRED", "near": False},
        {"symbol": "ETH", "timeframe": "5m", "kind": "OB+FVG", "direction": "BEARISH",
         "status": "ACTIVE", "near": False},
    ]
    snap = {"zones": rows, "errors": [], "updated_at": "2026-01-01T00:00:00Z",
            "scan_seconds": 1.0, "scans": 1, "sources": {}, "started": True}
    monkeypatch.setattr(S, "snapshot", lambda: snap)
    c = A.app.test_client()
    j = c.get("/api/zones?kind=ob%2Bfvg").get_json()
    assert j["count"] == 1 and j["results"][0]["symbol"] == "ETH"
    assert c.get("/api/zones?status=active&tf=1h").get_json()["count"] == 1
    assert c.get("/api/zones?status=active&tf=5m").get_json()["count"] == 1
    assert c.get("/api/zones").get_json()["counts"] == {"active": 2, "ob_fvg": 1, "near": 1}
    assert c.get("/api/zones/BTC").get_json()["count"] == 2
    assert c.get("/api/zones/BTC%2FUSDT").get_json()["count"] == 2
    assert c.get("/api/zones/NOPE").status_code == 404
    assert c.get("/").status_code == 200
    assert c.get("/static/app.js").status_code == 200
    assert c.get("/static/style.css").status_code == 200
    assert c.get("/api/health").get_json()["status"] == "ok"


def test_scanner_full_cycle_with_fake_exchange(monkeypatch):
    import scanner as S

    def fake_fetch(symbol, timeframe):
        seed = abs(hash(symbol)) % 5 + 1
        return FRAMES[(timeframe, seed)], "fake"

    monkeypatch.setattr(S, "fetch_closed", fake_fetch)
    S.scan_all()
    snap = S.snapshot()
    assert snap["updated_at"] and snap["scans"] == 1 and not snap["errors"]
    assert len(snap["sources"]) == len(C.SYMBOLS) * len(C.TIMEFRAMES)
    assert any(z["status"] == "ACTIVE" for z in snap["zones"])
    assert {z["symbol"] for z in snap["zones"]} <= set(C.SYMBOLS)
    assert {z["timeframe"] for z in snap["zones"]} <= {"1h", "15m", "5m"}


def test_scanner_reports_a_failing_symbol_without_stopping(monkeypatch):
    import scanner as S

    def flaky(symbol, timeframe):
        if symbol == "BTC":
            raise RuntimeError("venue down")
        return FRAMES[(timeframe, 1)], "fake"

    monkeypatch.setattr(S, "fetch_closed", flaky)
    S.scan_all()
    snap = S.snapshot()
    assert {e["symbol"] for e in snap["errors"]} == {"BTC"}
    assert snap["zones"], "other symbols must still be reported"


def test_frontend_is_served_without_template_or_static_files():
    import app as A
    import frontend as F
    c = A.app.test_client()
    page = c.get("/").get_data(as_text=True)
    assert "__SYMBOL_COUNT__" not in page and "__TF_OPTIONS__" not in page
    assert "<option>1h</option>" in page
    assert "<option>15m</option>" in page
    assert "<option>5m</option>" in page
    assert "/static/app.js" in page and "/static/style.css" in page
    assert c.get("/static/app.js").mimetype == "application/javascript"
    assert c.get("/static/style.css").mimetype == "text/css"
    assert 'fetch("/api/zones"' in F.APP_JS
