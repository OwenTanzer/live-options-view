# Fast predictor — `paper-multi/predictor/`

One consolidated script that makes the 1-minute predictions the fast
way. Same method as rounds 1–7 (`patterns_lessons.json` v11): ridge
λ=10 on 53 PAT4 past-only features, SIGNOLS + OLS, selective rule
AGREE_OPP_TOP10 with the F7 top-11-coin restriction and train-fitted
linear calibration. Research only — no loop restarted, no loop code
changed, no cron created. The round-1–7 harness folders are untouched.

## Files

| file | what it is |
|---|---|
| `predict.py` | the entry point (see below; incl. `batch` mode) |
| `pklib.py` | shared library: cache build/load/save/extend, API fetch, gap fill, 60-min authoritative rewrite, vectorised gap/sparsity, batched sparsity (`sparsity_at_ks`), append-only gap merge (`merge_fetched_gap`). Cache now also carries opens/highs/lows; `save_cache` preserves them when a caller only knows closes/vols |
| `build_cache.py` | one-time cache build from the backend JSONs + API gap fill |
| `compile_1min.py` | the 1-minute compile script: incremental API gap + 60-min OHLC rewrite into the cache (one parallel fetch serves both); `--full` rebuilds from backend JSONs, `--backend` merges backend files for deep-history fills |
| `derive_horizons.py` | derives 5/15/30/45/60-min OHLCV bars from the compiled 1-min data into `bars_multi.npz`; incremental tail re-derive, bars finalised only once settled (60-min lag); `--full` derives the whole grid, `--verify` checks the bars |
| `run_pipeline.py` | the combined pipeline: compile → derive → predict (60-step chain), timed against the 30s budget |
| `build_weights.py` | one-time fit of the frozen weights (full-grid, ~41s) |
| `verify.py` | the five verification checks (see below) |
| `benchmark_batch_20261128.json` | large-scale batch benchmark (naive vs batched, 30s budget) |
| `cache_1min.npz` | the live 1-min cache (grid/opens/highs/lows/closes/vols/syms, ~368 MB, uncompressed) |
| `bars_multi.npz` | the derived horizon bars (per horizon: grid/open/high/low/close/vol, ~121 MB) |
| `weights.npz` / `weights.json` | frozen fitted weights + q90 + calibration + metadata |
| `verify_cache_2026-11-28-1200.npz` | frozen hour-forecast inputs (for check 2) |
| `verify_report_*.json` | verification reports |
| `predict_*.json` | prediction outputs (one per run) |

## How to run

```bash
cd ~/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/predictor
python3 predict.py                 # 1-step + 60-step chain, bar k = now
python3 predict.py onestep         # 1-step predictions only
python3 predict.py chain           # 60-step recursive chain only
python3 predict.py --no-fetch onestep   # skip the API update (cache must be current)
python3 predict.py --with-spots    # also fetch live spot prices (+~10s)
python3 predict.py --bar-k 2026-11-28T18:00:00Z chain   # reproduce a past bar
python3 predict.py --cache verify_cache_2026-11-28-1200.npz --bar-k 2026-11-28T18:00:00Z --no-fetch chain
                                   # reproduce the 12:00 CST hour forecast exactly
python3 predict.py batch --bars 2026-11-28T18:00:00Z..2026-11-28T19:00:00Z --steps 120 --no-fetch
                                   # 61 chains x 120 steps in one process (~12s)
python3 predict.py batch --bars 2026-11-28T18:00:00Z..2026-11-28T19:00:00Z --steps 240
                                   # same, with one shared fetch (see Batch mode)
python3 verify.py                  # run all five verification checks (~2 min)
python3 compile_1min.py            # compile the 1-min data (incremental)
python3 derive_horizons.py         # derive the 5/15/30/45/60-min bars (incremental)
python3 run_pipeline.py            # compile + derive + predict, timed vs 30s
```

`--bar-k` takes an ISO UTC timestamp; it fixes bar k and fetches the
authoritative rewrite window ending at k (no gap fill beyond k).

## What it outputs

- Stdout: bar k (UTC + CST), valid-coin count, step-1 top 5, selective
  F7 calls, the top chain sum labelled [NOT a validated prediction],
  total runtime with a timing breakdown.
- `predict_<YYYYMMDD-HHMM>.json`: same shape as the hour-forecast JSON
  (`hour_forecast_2026-11-28-1203.json`), plus the onestep section
  (per-coin step-1 SIGNOLS/OLS, boardR, r1, selective flags, calibrated
  prediction) and the derived 5/15/30/45/60-min chain sums, flagged
  `horizon_chain_sums_validated: false` (backtested 2026-11-28: direction
  at chance, MAE 2-4x zero on every horizon, including the 45m chain sum
  — the sums are computed as backtest inputs and research record, NOT
  forecasts).
- **Step-1 calls** (added 2026-11-28, C1+C4 filter from
  `~/workspace/research/step1-verification-2026-11-28.md`): each
  onestep row carries `step1_call_C1C4` — true only when the OLS
  step-1 sign agrees with the board AND the coin's frozen train
  bar-presence is ≥ 0.9 (drops AAVE, ASTER, BCH, BNB, CRO, PEPE,
  SHIB, VVV, WLFI; presence in `weights.json`, computed over the
  FINAL2 train window). The top level lists the emitted calls as
  `step1_calls_C1C4`. Held-out: 54.53%/54.55% direction, MAE beats
  zero on FINAL and FINAL2 (base OLS 52.77%/52.36%). The filter only
  marks calls; the chain and selective flags are untouched.

- **Down-fade calls** (added 2026-11-28, from
  `~/workspace/research/prediction-fix-downfade-2026-11-28.md`):
  `run_pipeline.py` reads the latest derived bars (`bars_multi.npz`)
  and emits a call at 5/15/45m when a coin's last settled bar was a
  >2-sigma down move (past-only trailing-30d sigma), predicting the
  next bar up by +m (5m +0.0229, 15m +0.0332, 45m +0.0873pp; m fitted
  May-October 2026 — a single-month fit flips sign at 15m/30m).
  Passes both legs at 5m (55.42%/51.58%), 15m (54.93%/53.78%) and 45m
  (63.67%/62.98%), fails at 30m/60m; the UP side fails (negative
  control). September third window confirms (45m 58.96%). Fires on
  ~2-3% of bars; predictions +0.02 to +0.09pp — real, not tradeable.

## How it is fast

- **Frozen weights** (`weights.npz`): fitted once by `build_weights.py`
  on the FINAL2 train window 2026-10-01..2026-11-11; `predict.py`
  never refits. The fit uses the full-grid feature path, exactly as
  `hour_forecast_run.py` did — a tail-slice fit differs by 2 train
  rows out of 1,106,204, which shifts the weights enough for the
  60-step chain to drift 0.0016pp (found during verification).
- **Persistent npz cache** (`cache_1min.npz`): built once from the
  backend JSONs; each run fetches only the gap since the last cached
  bar, plus a 60-minute authoritative rewrite (below). Cache load
  ~0.3s, save ~0.7s.
- **Tail-slice features**: the PAT4 features at bar k need at most
  90 days of lookback (rangePos90), so `compute_features` runs on the
  last 95 days only (~7–12s) instead of the whole May–Nov grid
  (~30–48s). Sparsity features at k are overridden from full-grid
  column scans (exact). Verified bit-identical to full-grid features
  at bar k (verify.py check 1: max diff 0.0).
- **Vectorised numpy throughout**: no per-row Python loops over the
  history (the harness's gap loop is replaced by a vectorised
  equivalent; the 29-coin rewrite fetch runs in parallel, 8 workers).

Measured runtimes (2026-11-28, this VM):

| path | time |
|---|---|
| slow path (`hour_forecast_run.py`, components) | ~85s (36s cache build + ~30s full-grid features + ~4s refit + ~15s fetch) |
| `predict.py` live, onestep (warm cache) | 16s |
| `predict.py` live, chain (15-min-stale cache) | 25s |
| `predict.py --no-fetch` onestep | ~10s |
| `predict.py --no-fetch` chain | 7.2s |

## Multi-horizon pipeline — compile + derive + predict in under 30s (added 2026-11-28)

`run_pipeline.py` runs the whole chain in one go: `compile_1min.py`
(incremental 1-min compile) → `derive_horizons.py` (incremental
horizon bars) → `predict.py --no-fetch --steps 60 chain` (the chain is
still computed, but the validated predictions presented are the step-1
C1+C4 calls and the down-fade calls from the derived bars; the
chain-sum horizon tops are NOT forecasts). Measured
2026-11-28 17:25 CST: **19.00s total — budget 30s: PASS** (compile
5.99s, derive 1.87s, predict 11.14s); re-measured 22.90s after the
narrowing + down-fade were added — still PASS.

How the budget holds: the 1-min cache and the derived-bars store
persist between runs, so each run only compiles the new minutes and
re-derives the tail. The one-time full build is outside the budget
(`compile_1min.py --full` ~34s, `derive_horizons.py --full` ~5s).

- **Compile** (`compile_1min.py`): the cache is the compiled 1-min
  store (grid + OHLCV per coin). Default run fetches one window per
  coin in parallel (8 workers) covering the gap since the last cached
  bar plus the last 60 minutes; the gap is filled append-only and the
  last 60 minutes are rewritten authoritatively from the API (same
  semantics as `pklib.rewrite_window`, with full OHLCV). `--backend`
  merges backend JSONs for deep-history fills the API gap cannot
  reach; `--full` rebuilds from the backend from scratch.
- **Derive** (`derive_horizons.py`): 5/15/30/45/60-min OHLCV bars
  resampled from the 1-min OHLCV — open = first open, high = max
  high, low = min low, close = last close, volume = sum of volumes;
  a bar exists iff at least one 1-min bar falls inside its window;
  clock-aligned (epoch-anchored; 45 divides 360, so 45-min bars are
  hour-cycle aligned too). Bars are finalised only once settled: a
  bar is stored only when it ends at or before now − 60 min, and each
  run re-derives the last 2 hours of windows to heal API rewrites.
  Full derive: 2.35s for all five horizons over the whole grid.
- **Predict**: the 5/15/30/45/60-min predictions are the chain prefix
  sums from the 1-min model (the same method round 7 tested for
  5/15/30/60; 45 is new output). The derived bars are the horizon
  DATA store — the predictions do not read them; a direct per-horizon
  model on the derived bars is not built (round 7: derived-5m beats
  direct-5m on direction but fails MAE; direct-60m fails both legs).

### Data semantics (learned while verifying)

- The backend's 1-min bars are **not** the final word for recent
  minutes: the hourly top-up sometimes writes a bar while its candle
  is still forming (vol 0, close = last trade), and the API later
  finalises it slightly differently (72 bars differed over the hour
  before the 12:00 forecast). Sparse coins (CRO) carry vol-0
  placeholder bars. So the last 60 minutes before bar k are taken
  **authoritatively from the live API**: rows the API covers are
  overwritten with its values, rows it does not cover are cleared to
  NaN. Older bars come from the backend as-is. Only the predictor
  folder's own cache is ever written; the backend JSONs are never
  touched.
- **Backend 1-min row order is `[time, low, high, open, close,
  volume]`** — the Coinbase API order, stored un-reordered by the
  backfill (see backfill.py's own docstring). An earlier note said
  `[time, open, high, low, close, volume]`; that was wrong, caught
  2026-11-28 by an OHLC consistency check on the compiled cache
  (4.78M low violations under the wrong order, 0 under the right
  one). Closes (r[4]) and volumes (r[5]) are the same either way,
  which is why the predictor never noticed. The round-7 volume work
  (`wf9_vol.py`) had the order right.
- **The backend 1hour files are not ground truth for hourly closes.**
  They carry stale mid-formation closes for ~17% of bars (82.9%
  exactly equal to the derived 60-min closes): the backfill is
  append-only, so an hourly candle fetched while the hour was forming
  was never refreshed. 120/290 sampled mismatched backend closes
  match an earlier 1-min close inside the same hour. The derived
  bars, built from completed 1-min candles, are the more trustworthy
  series. The derived bars' own internal check is exact: the 5-min
  close equals the 1-min close at the bar end on 1,380,500/1,380,500
  bars (the only 21 mismatches before the fix were a single truncated
  tail bar; the derive now only emits bars ending at or before the
  watermark).
- The Coinbase candles API is **nondeterministic for recent candles**:
  identical requests minutes apart return slightly different closes
  (three identical `[17:00,18:00]` fetches returned 57, 61, 57 bars).
  A live re-fetch therefore cannot reproduce a past forecast to 1e-6;
  the frozen inputs (`verify_cache_2026-11-28-1200.npz`) are the only
  "same inputs" that exist. A live run is expected to differ from a
  past forecast by up to ~0.1pp step-1 on the worst coin from replica
  noise alone.

## Batch mode — large-scale chains (added 2026-11-28)

`predict.py batch --bars START..END --steps N` runs one chain per
minute in the range, all in one process. The naive way to run B
chains is B separate invocations, each paying cache load + API fetch
+ a 7–20s tail-feature computation. Batch mode pays those once:

- **One tail-feature pass** for a slice covering all bars (each bar
  still gets ≥95 days of warm-up, so the features are bit-identical
  to the single-bar runs).
- **One batched sparsity override** (`pklib.sparsity_at_ks`): the
  full-grid ffill/R is built once and every bar's four sparsity
  features are looked up by searchsorted — 0.4s for 60 bars, vs
  ~2.3s per bar for the single-call version (60 calls ≈ 136s).
- **One Chain with B>1**: the round-7 `Chain` class already supports
  a batch dimension; the per-step maths is identical and fully
  vectorised across (batch × coins).
- **One shared fetch** (unless `--no-fetch`): a single parallel
  `fetch_window` covers both the gap fill (append-only merge) and
  the authoritative 60-min rewrite ending at the last bar.

The model does not change: same 53 PAT4 features, same frozen
weights, same clip, same chain maths. A 240-step batch also yields
the 120-step prefix sums (a 240-step chain's first 120 steps ARE the
120-step chain — verified 0.00 diff).

### Profile (measured 2026-11-28, frozen cache, VM loaded by backfill)

| component | time |
|---|---|
| cache load | ~0.2–1.0s |
| tail features (one pass, 95d slice) | 7–20s (dominant; varies with VM load) |
| batched sparsity (60 bars) | ~0.4–1.9s |
| chain loop, B=1, 60 steps | 0.06s |
| chain loop, B=1, 120 steps | 0.11s |
| chain loop, B=60, 120 steps | 0.58s |
| chain loop, B=60, 240 steps | 0.97s |
| parallel `fetch_window`, 60-min window, 29 coins | 2.7s |
| sequential gap fill, 60-min gap (old path) | 13.1s |

### Benchmark — workload 60 bars × 120 steps + 60 bars × 240 steps, 29 coins

Measured 2026-11-28 (`benchmark_batch_20261128.json`; bars
18:24–19:23 UTC). Naive times are measured per invocation and
extrapolated ×60 (each invocation pays cache load + tail features);
batched times are measured end to end.

| path | time |
|---|---|
| naive, warm cache (120 invocations) | 1,225s extrapolated (11.7s per 120-step, 8.7s per 240-step invocation) |
| naive, live (120 invocations) | 1,331s extrapolated (11.1s per live 120-step invocation) |
| **batched, warm cache, 240 steps** (yields 120-step prefixes) | **12.0s** (load 0.18s, features 9.67s, chain 0.93s) |
| **batched, warm cache, 120 steps** | **11.9s** |
| **batched, one shared fetch, 240 steps** (scratch cache 60 min stale) | **11.9s** (shared fetch 2.76s, 1,587 bars merged) |

**Speedup: ~102×. 30-second budget: PASS both ways** — warm cache
12.0s, with one shared fetch 11.9s. The budget covers the whole
workload because the fetch is amortised (one parallel fetch for all
60 chains) and the tail features are computed once. The remaining
bottleneck is the tail-feature pass (~70–80% of the runtime); it is
already minimal for exactness (90-day lookback + 95-day EWMA
warm-up), so a further cut would need a precomputed feature cache —
not built, and not needed while the workload fits in 30s.

### Batch verification (verify.py check 4, 2026-11-28)

Batch outputs are bit-identical to the single-bar runs on the same
inputs: bar 18:00 in a 6-bar batch reproduces the saved 12:00 hour
forecast exactly (step-1, 60-min SIGNOLS/OLS sums, rank order — all
0.0); batch step-1 matches the in-process direct model at all 6 bars
(max 4.89e-05, within the 4-decimal JSON storage bound of 5.1e-05);
batch 60-min sums at bar 18:03 match a single-chain run at the same
bar (0.00). In the benchmark, batched vs single-chain 240-step sums
matched 0.00 at 3 sampled bars, and batch-240 prefix-120 matched a
separate batch-120 run 0.00 on all 60 bars.

One honest limit: the batch bar 19:16 UTC vs the *saved* 13:16
forecast differs by up to 0.50pp (SIGNOLS) / 0.10pp (OLS) — not a
batching error (batch vs single on the same current cache is 0.00),
but live-cache drift: later API rewrites changed the recent bars
after the forecast was made (replica noise). No frozen inputs exist
for the 13:16 forecast, so it cannot be reproduced exactly; the
frozen-input exactness is proven by the 12:00 forecast instead.

## Verification (`verify.py`, 5/5 pass 2026-11-28)

1. **Tail vs full features at bar k**: max abs diff **0.0** over all
   53 PAT4 features + boardR/r1/R (tolerance 1e-6). (First attempt
   failed on `last_moved_R` by 8e-06: the sparsity override had built
   R from raw float64 closes instead of the harness's float32 ffilled
   closes — fixed in `pklib.sparsity_at_k`.)
2. **Hour-forecast reproduction** (frozen inputs, bar k 18:00 UTC):
   step-1 SIGNOLS max diff **0.0**; 60-min SIGNOLS and OLS sums max
   diff **0.0**; rank order identical; top pick HYPE 1.0058pp both.
   (First attempt with tail-slice-fitted weights was off by 0.0016pp
   in the sums — fixed by fitting the weights on the full grid.)
3. **FINAL2 held-out selective scoring** (Nov 11–28, saved weights):
   full coverage 52.37% (ref 52.37%), base selective 61.57% (ref
   61.59%) at 3.32% coverage, F7 selective **63.80%** (ref 63.85%) at
   1.28% coverage, n=7,945 (ref 7,942); F7 calibrated MAE −6.0% vs
   zero (ref −6 to −7.3%). Denominator differs by 12 rows in 622,593
   (0.002% — backend top-up filled a few late-Nov minutes between
   the round-6 cache build and this cache).

Full numbers in `verify_report_20261128-1840.json` (checks 1–3) and
`verify_report_20261128-1945.json` (checks 1–4, incl. batch).

4. **Batch equivalence** (frozen cache, 6 bars × 60 steps): bar 18:00
   vs saved hour forecast — step-1, 60-min SIGNOLS/OLS sums, rank
   order, all **0.0**; batch step-1 vs in-process direct model at all
   6 bars — max **4.89e-05** (4-decimal JSON storage bound); batch
   60-min sums at bar 18:03 vs a single-chain run — **0.0** both
   variants. (First version of this check failed on the step-1
   comparison at 4.89e-05 against a 1e-6 tolerance — that was the
   JSON's 4-decimal rounding, not a model difference; tolerance
   corrected to the storage bound 5.1e-05.)

5. **C1+C4 step-1 call filter flags** (added 2026-11-28): the flags
   in the check-2 output are self-consistent with the stored OLS /
   boardR values and the frozen train bar-presence, the top-level
   `step1_calls_C1C4` list matches the flagged rows, and the frozen
   dropped-coin set is the 9 coins from the step-1 verification.

## Honest accuracy caveat (rounds 1–7, do not remove)

- Full-coverage 1m direction 52.8% out-of-sample; selective F7
  66.25%/63.85% held-out at ~1.3% coverage. 90% is out of reach on
  these bars (oracle caps ~53%).
- The recursive chain dies at step 2: step-1 direction 52.2–52.5%,
  step 2 47.1–47.5% (at chance), corr ~0.000 from step 2; chained MAE
  balloons (step 60: 0.274pp vs 0.077 for predicting nothing). The
  60-min sums are the model's output, not reliable predictions.
- The F7 selective edge is strictly a 1-step phenomenon.

## Refreshing

- **Cache**: `predict.py` updates it on every live run (gap fill +
  rewrite + save). To rebuild from scratch: `python3 compile_1min.py
  --full` (~34s: ~30s from backend JSONs + ~3s API gap fill + save).
  `compile_1min.py` (no flags) is the incremental compile.
- **Weights**: only refit if the method changes (new features, new
  train window, new model). `python3 build_weights.py` (~41s, fits
  on the full grid from the live cache; asserts the train window
  matches the frozen cache). `predict.py` never refits.
