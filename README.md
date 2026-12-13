# Crypto OB + FVG Zones

Standalone dashboard for **Order Block (OB)** and **Fair Value Gap (FVG)** zones on 17 USDT markets,
1H and 15M. No bias filter, no regime filter, no 5M trigger and no order placement: it shows where the
zones are and where price is relative to them.

## Where the numbers come from
* `poi_factors.py` and `data.py` are copied unchanged from the btc-eth-smc repository.
* `zones.py` holds the OB/FVG detection copied from btc-eth-smc `mtf_engine.find_setups`. One edit: the
  bar length is read from the timeframe instead of being fixed at 15M, so the same code runs on 1H.
* The page, script and stylesheet live in `frontend.py` (files named .html/.js/.css lost their extension on upload).
* Candles: CoinDCX first, then Bybit, OKX, Gate.io (same order as btc-eth-smc).

## Zone types
| Type | Meaning |
|---|---|
| OB | order block left by a displacement break of structure |
| FVG | fair value gap left by the same displacement leg |
| OB+FVG | an order block with a same-leg FVG touching or overlapping it |

Status: **ACTIVE** (confirmed, not expired, not fully traded through), **MITIGATED**, **EXPIRED**.
Entry is the middle of the zone, stop sits beyond the zone wick. These are planning levels, not advice.

## Configuration (`config.py`)
Detection values are those of btc-eth-smc. Three switches that made the main dashboard almost silent are
**off** here, each marked with its old value: `require_liquidity_sweep`, `require_structure_confirmation`,
`require_retest` (all `True` there). Set `require_ob_fvg_overlap` to `True` to keep only OB+FVG zones.

## API
`GET /api/zones?kind=OB%2BFVG&tf=1h&status=ACTIVE&direction=BULLISH` · `GET /api/zones/BTC` · `GET /api/health`

## Run
```bash
pip install -r requirements.txt
python app.py            # http://127.0.0.1:5000
pytest test_zones.py
```
Render: start command `gunicorn app:app` (`gunicorn.conf.py` sets one worker, so there is one scanner).
The first scan takes a minute; the page says "First scan running…" until it finishes.
