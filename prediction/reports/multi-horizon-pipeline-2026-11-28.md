# Multi-horizon pipeline — 1-min compile, 5/15/30/45/60-min bars, predictions in 19s

2026-11-28, Cian's order: a script for compiling 1-minute data, use
1-minute data for the 5/15/30/45/60-minute crypto data, a script for
making the extra data, and the combination of compiling + predicting
in under 30 seconds. Done the same evening.

## The pipeline (`run_pipeline.py`)

`compile_1min.py` → `derive_horizons.py` → `predict.py --no-fetch
--steps 60 chain`. Measured 2026-11-28 17:25 CST: **19.00s total,
budget 30s: PASS** (compile 5.99s, derive 1.87s, predict 11.14s).
The 45-min prediction is new output: 45m top LINK +3.7272 (SIGNOLS
sum of the first 45 chain steps). The 45m horizon was never tested
under the strict harness — the chain-sum 45 is new output, not a
verified model.

The budget holds because both stores persist between runs: the 1-min
cache and the derived-bars store are only updated incrementally (new
minutes in, tail re-derived). One-time full builds are outside the
budget (compile --full ~34s, derive --full ~5s).

- **Compile** (`compile_1min.py`): the cache (`cache_1min.npz`,
  368 MB) is the compiled 1-min store — grid + OHLCV per coin,
  float64, append-only. Each run fetches one window per coin in
  parallel (8 workers) covering the gap since the last cached bar
  plus the last 60 minutes; the gap is filled append-only and the
  last 60 minutes are rewritten authoritatively from the API.
  `--backend` merges backend JSONs for deep-history fills;
  `--full` rebuilds from the backend from scratch.
- **Derive** (`derive_horizons.py`): 5/15/30/45/60-min OHLCV bars
  resampled from the 1-min OHLCV (open = first open, high = max
  high, low = min low, close = last close, volume = sum of
  volumes; a bar exists iff at least one 1-min bar falls inside
  its window; clock-aligned, epoch-anchored). Bars are finalised
  only once settled (ends at or before now − 60 min); each run
  re-derives the last 2 hours of windows to heal API rewrites.
  Full derive: 2.35s for all five horizons over the whole grid
  (5m 1,501,745 bars; 15m 505,122; 30m 255,152; 45m 168,439;
  60m 128,593).
- **Predict**: the 5/15/30/45/60-min predictions are the chain
  prefix sums from the 1-min model (45 added to `predict.py` in
  both single-chain and batch modes). The derived bars are the
  horizon DATA store; the predictions do not read them. A direct
  per-horizon model on the derived bars is not built (round 7:
  derived-5m beats direct-5m on direction but fails MAE;
  direct-60m fails both legs).

## Two corrections to the record

1. **Backend 1-min row order is `[time, low, high, open, close,
   volume]`** — the Coinbase API order, stored un-reordered by the
   backfill (see backfill.py's own docstring). An earlier note said
   `[time, open, high, low, close, volume]`; that was wrong. Caught
   by an OHLC consistency check on the compiled cache: 4,781,763
   low violations under the wrong order, 0 under the right one
   (7,451,171 finite OHLC rows, 0 high / 0 low violations).
   Closes (r[4]) and volumes (r[5]) are the same either way, which
   is why the predictor never noticed. Round 7's volume work
   (`wf9_vol.py`) had the order right.
2. **The backend 1hour files are not ground truth for hourly
   closes.** They carry stale mid-formation closes for ~17% of
   bars (82.9% exactly equal to the derived 60-min closes; worst
   BTC $44.42 on 2026-05-10 03:00 UTC): the backfill is
   append-only, so an hourly candle fetched while the hour was
   forming was never refreshed. 120/290 sampled mismatched backend
   closes match an earlier 1-min close inside the same hour. The
   derived bars, built from completed 1-min candles, are the more
   trustworthy series. The derived bars' own internal check is
   exact: the 5-min close equals the 1-min close at the bar end on
   1,380,500/1,380,500 bars.

## Verification

- `verify.py` 5/5 PASS after the changes
  (`verify_report_20261128-2335.json`), including the C1+C4 check.
- `save_cache` preserves the OHLC columns when a caller (predict.py)
  saves without them: after the full pipeline run the cache still
  holds 7,451,176 finite OHLC rows, 0 violations.
- The derive only emits bars ending at or before the watermark
  (a truncated tail bar was the only source of 5-min mismatches
  before the fix).

## Files

- `predictor/compile_1min.py`, `predictor/derive_horizons.py`,
  `predictor/run_pipeline.py`
- `predictor/cache_1min.npz` (368 MB, with OHLC),
  `predictor/bars_multi.npz` (121 MB)
- `predict.py`: 45-min prefix added (single-chain + batch);
  `pklib.py`: OHLC-aware cache load/save/build/extend
