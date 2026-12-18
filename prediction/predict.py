#!/usr/bin/env python3
"""Fast predictor — one consolidated script for the 1-minute predictions.

Usage:
  python3 predict.py                     # 1-step + 60-step chain, now
  python3 predict.py onestep             # 1-step predictions only
  python3 predict.py chain               # 60-step recursive chain only
  python3 predict.py --bar-k 2026-11-28T18:00:00Z chain
                                         # reproduce a past bar (no fetch)
  python3 predict.py --no-fetch onestep  # skip the API gap update
  python3 predict.py --with-spots        # also fetch live spot prices
  python3 predict.py --out DIR           # output directory (default: here)
  python3 predict.py --steps 120 chain  # 120-step chain (2 hours)
  python3 predict.py batch --bars 2026-11-28T18:00:00Z..2026-11-28T19:00:00Z --steps 120 [--no-fetch]
                                         # 61 chains x 120 steps in one process (see below)

Batch mode (added 2026-11-28): many chains at once. The naive way to
run B chains is B invocations, each paying cache load + fetch + a
7-20s tail-feature computation. Batch mode pays those once: one tail
slice covering all bars, one batched sparsity override
(pklib.sparsity_at_ks, ~0.4s for 60 bars vs ~2.3s per bar singly),
one Chain with B>1, one shared parallel fetch, one JSON write. Same
model, same frozen weights, same clip, same chain maths — outputs
are bit-identical to the single-bar runs (verify.py check 4).
Measured 2026-11-28: workload 60 bars x 120 steps + 60 bars x 240
steps = 12.0s warm cache, 11.9s with one shared fetch (naive: ~1,225s
warm / ~1,331s live extrapolated) — ~102x speedup, inside the 30s
budget both ways. The remaining bottleneck is the tail-feature pass
(~70-80% of the runtime); it is already minimal for exactness.

What it does (method = rounds 1-7, patterns_lessons.json v11):
  * loads the persistent 1-min cache (built once by build_cache.py),
    fetches ONLY the gap since the last cached bar from the Coinbase
    public candles API, merges it into the cache (backend files untouched);
  * computes the 53 PAT4 features on the last 95 days only (the longest
    lookback is the 90-day range position) instead of the whole grid;
  * applies the FROZEN fitted weights (weights.npz — SIGNOLS_pat4 +
    OLS_pat4, ridge lam=10, fitted on the FINAL2 train window
    2026-10-01..2026-11-11; predict.py NEVER refits);
  * applies the selective rule AGREE_OPP_TOP10 (model agrees with board,
    board opposes the coin's own last return, |pred| >= train q90) with
    the F7 top-11-coin restriction, and the train-fitted linear
    calibration (a + b*pred) for selective calls;
  * step-1 calls carry the C1+C4 filter (step1-verification-2026-11-28):
    a call is emitted only when the OLS step-1 sign agrees with the
    board and the coin's frozen train bar-presence is >= 0.9 (drops
    AAVE, ASTER, BCH, BNB, CRO, PEPE, SHIB, VVV, WLFI). Held-out
    54.53%/54.55% direction, MAE beats zero on both windows. The
    filter only marks calls (step1_call_C1C4); the chain maths and
    the selective flags are untouched.
  * chain mode runs the round-7 recursive chain (Chain from
    wf10_recursive.py, imported unchanged) and derives the 5/15/30/60m
    predictions as sums of the first 5/15/30/60 steps. --steps N
    overrides the chain length (default 60 = 1 hour; 120 = 2 hours);
    the full sum is reported as pred_<N>min_pp_* (pred_60min_pp_* is
    kept for N=60 so older readers still work).

Speed (measured 2026-11-28, this VM):
  * slow path (hour_forecast_run.py): ~36s cache build from JSONs +
    ~30s full-grid features + ~4s refit + ~15s API fetch  ~= 85s
    end to end.
  * this script, live: onestep 16s (warm cache) / chain 25s (cache
    15 min stale) — cache load 0.4s, API gap fill 1-14s (depends on
    staleness), API rewrite 2.4s (parallel, 8 workers), tail features
    7-12s, chain 0.1s.
  * this script, --no-fetch (cache already current): onestep ~10s,
    chain 7.2s. The model/chain itself is <0.2s; features dominate.

Data semantics (learned 2026-11-28 while verifying against the hour
forecast — see verify.py): the backend's 1-min bars are NOT the final
word for recent minutes. The hourly top-up sometimes writes a bar for
a minute while its candle is still forming (vol 0, close = last trade)
and the API later finalises it slightly differently — 72 bars differed
over the hour before the 12:00 forecast, and sparse coins (CRO) carry
vol-0 placeholder bars. So the last 60 minutes before bar k are taken
AUTHORITATIVELY from the live API: rows the API covers are overwritten
with its values, rows it does not cover are cleared to NaN. Older bars
come from the backend as-is. The predictor cache is the only file ever
written; the backend JSONs are never touched.

HONEST ACCURACY CAVEAT (rounds 1-7, do not remove):
  * Full-coverage 1m direction 52.8% out-of-sample; selective F7
    66.25%/63.85% held-out at ~1.3% coverage. 90% is out of reach on
    these bars (oracle caps ~53%).
  * The recursive chain dies at step 2: step-1 direction 52.2-52.5%,
    step 2 47.1-47.5% (at chance), corr ~0.000 from step 2; chained
    MAE balloons (step 60: 0.274pp vs 0.077 for predicting nothing).
    The 60-min sums are the model's output, not reliable predictions.
  * The F7 selective edge is strictly a 1-step phenomenon.
"""
import argparse, gc, json, os, sys, time
from datetime import datetime, timezone, timedelta
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
R3 = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/method-refinement-2026-11-28-round3"
R7 = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/method-refinement-2026-11-28-round7"
sys.path.insert(0, HERE)
sys.path.insert(0, R3)
sys.path.insert(0, R7)
import pklib as pk
import wf_harness5 as h5
from wf10_recursive import Chain, HIST, STEPS, CLIP_PP, LAM

CAVEAT = ("Round 7 backtest: the recursive chain dies at step 2 — step-1 "
          "direction 52.2-52.5%, step 2 47.1-47.5% (at chance), corr ~0.000 "
          "from step 2, chained MAE balloons (step 60: 0.274pp vs 0.077 for "
          "predicting nothing), F7 selective edge is strictly 1-step. "
          "60-min sums are the model's output, not reliable predictions.")


def load_weights():
    z = np.load(pk.WEIGHTS_NPZ)
    with open(pk.WEIGHTS_JSON) as fh:
        meta = json.load(fh)
    sgn = {"mu": z["sgn_mu"], "sd": z["sgn_sd"],
           "ym": float(z["sgn_ym"]), "w": z["sgn_w"]}
    ols = {"mu": z["ols_mu"], "sd": z["ols_sd"],
           "ym": float(z["ols_ym"]), "w": z["ols_w"]}
    return sgn, ols, float(z["q90"]), float(z["calib_a"]), float(z["calib_b"]), meta


def step1_call_mask(step1_ols, boardR, syms, meta):
    """C1+C4 step-1 call filter (step1-verification-2026-11-28).

    Emit a step-1 call only when sign(OLS pred) == sign(boardR) (C1:
    board agreement) and the coin's frozen train bar-presence >= 0.9
    (C4: drop sparse coins; presence lives in weights.json, computed
    over the FINAL2 train window 2026-10-01..2026-11-11). Held-out:
    FINAL 54.53% / FINAL2 54.55% direction, MAE beats zero on both
    windows (base OLS 52.77% / 52.36%). The filter only marks which
    step-1 calls are emitted; it never changes the model, the chain
    maths, or the selective flags. Works for a (C,) vector or a
    (B, C) batch array (the presence mask broadcasts over bars)."""
    pres = meta.get("bar_presence_train", {})
    thr = meta.get("step1_call_filter", {}).get("presence_threshold", 0.9)
    keep = np.array([pres.get(s, 0.0) >= thr for s in syms], dtype=bool)
    agree = (np.isfinite(step1_ols) & np.isfinite(boardR) &
             (step1_ols != 0) & (boardR != 0) &
             (np.sign(step1_ols) == np.sign(boardR)))
    return agree & keep


def tail_features(grid, closes, vols, syms, k, now_ts):
    """PAT4 features on the last TAIL_DAYS of the grid, ending at row k.
    Returns (gH_tail, f dict, validH_tail, k_tail). Bit-identical to the
    full-grid computation at row k (verified in verify.py): every rolling
    window is <= 90d, EWMA has 95d of warm-up, and the sparsity features
    at k are overridden from the full grid below."""
    n_tail = pk.TAIL_DAYS * 1440
    s0 = max(0, k - n_tail + 1)
    g1, c1, v1 = grid[s0:k + 1], closes[s0:k + 1], vols[s0:k + 1]
    gH, closesH, volsH, validH = h5.build_hbars(g1, c1, v1, 1)
    f = h5.compute_features(gH, closesH, volsH, syms, 1, valid=None)
    pres, gap = pk.vectorised_gap(validH)
    f["pres"], f["gap_bars"] = pres, gap
    k_tail = k - s0
    # exact sparsity at k from the FULL grid (cheap column scans)
    sp = pk.sparsity_at_k(closes, k)
    for nm in ("pres", "gap_bars", "mins_since_move", "last_moved_R"):
        f[nm][k_tail] = sp[nm]
    return gH, f, validH, k_tail


def assemble_row(f, k, feats):
    X = np.column_stack([f[ft][k].reshape(-1) for ft in feats])
    return X


def tail_features_multi(grid, closes, vols, syms, ks):
    """PAT4 features on ONE tail slice covering bars ks (grid indices).
    Slice starts at min(ks) - TAIL_DAYS*1440 + 1 so EVERY bar has >=95d
    of warm-up — bit-identical to the single-bar tail slice at each bar
    (windows are <=90d and the EWMA is converged at 95d; verified in
    verify.py check 4). The four sparsity features are overridden at
    every bar from the full grid in ONE batched call (pk.sparsity_at_ks),
    not one ~2.3s call per bar. Returns (gH, f, validH, ks_tail)."""
    n_tail = pk.TAIL_DAYS * 1440
    ks = np.asarray(ks, dtype=np.int64)
    k_min, k_max = int(ks.min()), int(ks.max())
    s0 = max(0, k_min - n_tail + 1)
    g1, c1, v1 = grid[s0:k_max + 1], closes[s0:k_max + 1], vols[s0:k_max + 1]
    gH, closesH, volsH, validH = h5.build_hbars(g1, c1, v1, 1)
    f = h5.compute_features(gH, closesH, volsH, syms, 1, valid=None)
    pres, gap = pk.vectorised_gap(validH)
    f["pres"], f["gap_bars"] = pres, gap
    ks_tail = ks - s0
    sp = pk.sparsity_at_ks(closes, ks)
    for nm in ("pres", "gap_bars", "mins_since_move", "last_moved_R"):
        f[nm][ks_tail] = sp[nm]
    return gH, f, validH, ks_tail


def run_chain_batch(f, gH, ks_tail, sgn, ols, feats, btc, C, n_steps):
    """Batched recursive chain (B bars at once). Identical maths to the
    single-bar chain loop in main(): same frozen features, same Chain
    class (which already supports B>1), same clip, same per-step
    hour/session features. Returns (pred_sg, pred_ols) shaped
    (steps, B, C) and clip_hits. Verified bit-identical to B=1 runs in
    verify.py check 4 (max diff 0.0)."""
    B = len(ks_tail)
    R = f["R"].astype(np.float64)
    ks = np.asarray(ks_tail)
    hist_idx = ks[:, None] - np.arange(HIST - 1, -1, -1)[None, :]
    Rmat = R[hist_idx]
    frozen_names = ["prior30", "logvolratio", "rangePos30", "rangePos90",
                    "dd30", "ret7d", "pres", "gap_bars", "mins_since_move",
                    "last_moved_R", "rank_prior30", "ret30d", "meanrev30",
                    "meanrev7"]
    frozen = {nm: f[nm][ks] for nm in frozen_names}
    chain = Chain(Rmat, btc, C,
                  e6_init=f["ewma6"][ks], e24_init=f["ewma24"][ks],
                  btc_e6_init=f["btc_ewma6"][ks][:, 0])
    pred_sg = np.full((n_steps, B, C), np.nan)
    pred_ols = np.full((n_steps, B, C), np.nan)
    clip_hits = []
    for s in range(n_steps):
        t_s = gH[ks] + s * 60
        hrs = (t_s // 3600) % 24
        hour_sin = np.sin(2 * np.pi * hrs / 24.0)
        hour_cos = np.cos(2 * np.pi * hrs / 24.0)
        session = ((hrs >= 13) & (hrs < 16)).astype(float)
        feats_c = chain.features(frozen, hour_sin, hour_cos, session)
        X = np.column_stack([feats_c[ft].reshape(-1) for ft in feats])
        ok = np.isfinite(X).all(axis=1)
        ps = np.full(X.shape[0], np.nan)
        po = np.full(X.shape[0], np.nan)
        ps[ok] = h5.ridge_pred(sgn, X[ok])
        po[ok] = h5.ridge_pred(ols, X[ok])
        fin = np.isfinite(ps)
        if fin.any():
            n_clip = int((np.abs(ps[fin]) > CLIP_PP).sum())
            if n_clip:
                clip_hits.append({"step": s + 1, "n_clipped": n_clip,
                                  "raw_max_abs_pp": round(float(np.nanmax(np.abs(ps))), 3)})
        ps_c = np.clip(ps, -CLIP_PP, CLIP_PP)
        po_c = np.clip(po, -CLIP_PP, CLIP_PP)
        pred_sg[s] = ps_c.reshape(B, C)
        pred_ols[s] = po_c.reshape(B, C)
        chain.advance(ps_c.reshape(B, C))
    return pred_sg, pred_ols, clip_hits


def parse_bars(spec, grid, stride=1):
    """Parse --bars: 'START..END' (ISO UTC, inclusive, 1-min grid) or a
    single ISO timestamp. With stride N, takes every Nth minute.
    Returns (ks grid indices, [timestamps])."""
    if ".." in spec:
        a, b = spec.split("..", 1)
        t0, t1 = pk.ts(a), pk.ts(b)
    else:
        t0 = t1 = pk.ts(spec)
    if t1 < t0:
        raise ValueError(f"--bars end {t1} before start {t0}")
    stamps = list(range(t0, t1 + 1, 60 * stride))
    ks = []
    for t in stamps:
        pos = int(np.searchsorted(grid, t))
        if pos >= len(grid) or int(grid[pos]) != t:
            raise ValueError(f"--bars: no grid bar at "
                             f"{datetime.fromtimestamp(t, timezone.utc).isoformat()}")
        ks.append(pos)
    return np.array(ks, dtype=np.int64), stamps


def main_batch(args):
    """Batch mode: many chains at once, one feature pass.

    The naive way to run B chains is B predict.py invocations, each
    paying cache load + API fetch + a 7-20s tail-feature computation
    (~8-25s per chain). Batch mode pays those once: one tail slice
    covering all bars, one shared parallel fetch, one Chain with B>1,
    one JSON write. The chain loop itself is ~0.1s for B=1 and ~0.6s
    for B=60 at 120 steps — it was never the bottleneck; the features
    were. Same model, same frozen weights, same clip, same chain maths;
    outputs are bit-identical to the single-bar runs (verify.py check 4).
    """
    t_start = time.time()
    timings = {}
    now = datetime.now(timezone.utc)
    now_ts = int(now.timestamp())
    n_steps = args.steps

    # ---- 1. cache ----
    t0 = time.time()
    grid, closes, vols, syms = pk.load_cache(args.cache)
    timings["cache_load_s"] = round(time.time() - t0, 2)
    C = len(syms)
    btc = syms.index("BTC")

    # ---- 2. bars ----
    ks, stamps = parse_bars(args.bars, grid, stride=args.stride)
    B = len(ks)
    max_k_ts = stamps[-1]
    print(f"batch: {B} bars "
          f"{datetime.fromtimestamp(stamps[0], timezone.utc).isoformat()} .. "
          f"{datetime.fromtimestamp(stamps[-1], timezone.utc).isoformat()}, "
          f"{n_steps} steps", flush=True)

    # ---- 3. ONE shared fetch (unless --no-fetch) ----
    cache_dirty = False
    if not args.no_fetch:
        t0 = time.time()
        grid, closes, vols = pk.extend_grid(grid, closes, vols, now_ts)
        # bars may have shifted if the grid was extended (it only appends)
        ks, stamps = parse_bars(args.bars, grid, stride=args.stride)
        last_bars = []
        for j in range(C):
            col = closes[:, j]
            fin = np.where(np.isfinite(col))[0]
            last_bars.append(int(grid[fin[-1]]) if len(fin) else pk.GRID_START)
        min_last = min(last_bars)
        if min_last < max_k_ts:
            # one parallel fetch covers both the gap and the
            # authoritative 60-min rewrite ending at max_k (fetch_start
            # is always <= max_k - 60min, so the rewrite window is
            # fully covered by the fetched dict)
            fetch_start = min(min_last + 60, max_k_ts - pk.REWRITE_MIN * 60)
            fetched = pk.fetch_window(syms, fetch_start, max_k_ts + 60)
            n_merged = pk.merge_fetched_gap(grid, closes, vols, syms, fetched)
            n_ch = pk.rewrite_window(grid, closes, vols, syms, fetched,
                                     max_k_ts - pk.REWRITE_MIN * 60, max_k_ts)
            timings["api_shared_fetch_s"] = round(time.time() - t0, 2)
            timings["api_bars_merged"] = int(n_merged)
            timings["api_rows_rewritten"] = int(n_ch)
            cache_dirty = (n_merged > 0 or n_ch > 0)
        else:
            timings["api_shared_fetch_s"] = 0.0
            print("  cache already covers the batch; no fetch needed",
                  flush=True)
    if cache_dirty:
        t0 = time.time()
        pk.save_cache(grid, closes, vols, syms, args.cache)
        timings["cache_save_s"] = round(time.time() - t0, 2)

    # ---- 4. ONE tail-feature pass for all bars ----
    t0 = time.time()
    gH, f, validH, ks_tail = tail_features_multi(grid, closes, vols, syms, ks)
    timings["tail_features_s"] = round(time.time() - t0, 2)
    print(f"  tail features for {B} bars: {timings['tail_features_s']}s",
          flush=True)

    # ---- 5. frozen weights + direct step-1 for all bars at once ----
    sgn, ols, q90, cal_a, cal_b, meta = load_weights()
    feats = meta["features"]
    Xk = np.column_stack([f[ft][ks_tail].reshape(-1) for ft in feats])
    okk = np.isfinite(Xk).all(axis=1)
    step1_sg = np.full((B, C), np.nan)
    step1_ols = np.full((B, C), np.nan)
    step1_sg.reshape(-1)[okk] = h5.ridge_pred(sgn, Xk[okk])
    step1_ols.reshape(-1)[okk] = h5.ridge_pred(ols, Xk[okk])
    boardR = f["boardR"][ks_tail]
    r1 = f["r1"][ks_tail]
    agree = (np.isfinite(step1_sg) & np.isfinite(boardR) &
             (np.sign(step1_sg) == np.sign(boardR)))
    opp = (np.isfinite(boardR) & np.isfinite(r1) &
           (boardR != 0) & (r1 != 0) & (np.sign(boardR) != np.sign(r1)))
    top = np.abs(step1_sg) >= q90
    sel_base = agree & opp & top
    top11_idx = {syms.index(s) for s in pk.TOP11 if s in syms}
    sel_f7 = sel_base & np.isin(np.arange(C), list(top11_idx))
    cal = cal_a + cal_b * step1_sg
    call_c1c4 = step1_call_mask(step1_ols, boardR, syms, meta)

    # ---- 6. ONE batched chain for all bars ----
    t0 = time.time()
    pred_sg, pred_ols, clip_hits = run_chain_batch(
        f, gH, ks_tail, sgn, ols, feats, btc, C, n_steps)
    timings["chain_steps_s"] = round(time.time() - t0, 2)
    s1_diff = float(np.nanmax(np.abs(pred_sg[0] - step1_sg))) \
        if np.isfinite(pred_sg[0]).any() else None
    print(f"  chain done ({n_steps} steps x {B} bars); "
          f"step-1 sanity max |chain-direct| = {s1_diff}", flush=True)

    # ---- 7. per-bar results ----
    prefix_steps = sorted({h for h in (5, 15, 30, 45, 60, 120, 240)
                           if h <= n_steps})
    results = []
    for bi in range(B):
        k_time = datetime.fromtimestamp(stamps[bi], timezone.utc)
        valid_k = validH[ks_tail[bi]]
        excluded = [syms[j] for j in range(C) if not valid_k[j]]
        rows = []
        for j, s in enumerate(syms):
            row = {
                "coin": s,
                "included_at_k": bool(valid_k[j]),
                "step1_pred_pp_SIGNOLS": (round(float(step1_sg[bi, j]), 4)
                                          if np.isfinite(step1_sg[bi, j]) else None),
                "step1_pred_pp_OLS": (round(float(step1_ols[bi, j]), 4)
                                      if np.isfinite(step1_ols[bi, j]) else None),
                "boardR_pp": (round(float(boardR[bi, j]), 4)
                              if np.isfinite(boardR[bi, j]) else None),
                "r1_pp": (round(float(r1[bi, j]), 4)
                          if np.isfinite(r1[bi, j]) else None),
                "selective_AGREE_OPP_TOP10": bool(sel_base[bi, j]),
                "selective_F7": bool(sel_f7[bi, j]),
                "step1_call_C1C4": bool(call_c1c4[bi, j]),
                "calibrated_pred_pp": (round(float(cal[bi, j]), 4)
                                       if bool(sel_f7[bi, j]) and np.isfinite(cal[bi, j])
                                       else None),
            }
            for h in prefix_steps:
                sg_h = pred_sg[:h, bi, j]
                ol_h = pred_ols[:h, bi, j]
                row[f"pred_{h}min_pp_SIGNOLS"] = (
                    round(float(np.nansum(sg_h)), 4)
                    if np.isfinite(sg_h).all() else None)
                row[f"pred_{h}min_pp_OLS"] = (
                    round(float(np.nansum(ol_h)), 4)
                    if np.isfinite(ol_h).all() else None)
            rows.append(row)
        ranked = sorted(
            [r for r in rows if r.get(f"pred_{n_steps}min_pp_SIGNOLS") is not None],
            key=lambda r: -r[f"pred_{n_steps}min_pp_SIGNOLS"])
        f7_calls = [r["coin"] for r in rows if r["selective_F7"]]
        results.append({
            "bar_k_utc": k_time.isoformat(),
            "bar_k_cst": (k_time - timedelta(hours=6)).strftime("%Y-%m-%d %H:%M:%S CST"),
            "excluded_at_k": excluded,
            "top_pick_SIGNOLS": ({"coin": ranked[0]["coin"],
                                  f"pred_{n_steps}min_pp_SIGNOLS": ranked[0][f"pred_{n_steps}min_pp_SIGNOLS"],
                                  f"pred_{n_steps}min_pp_OLS": ranked[0][f"pred_{n_steps}min_pp_OLS"]}
                                 if ranked else None),
            "selective_F7": f7_calls,
            "step1_calls_C1C4": [syms[j] for j in range(C) if call_c1c4[bi, j]],
            "onestep": rows,
            "chain": {"steps": n_steps, "clip_pp": CLIP_PP,
                      "clip_hits": clip_hits,
                      f"ranked_{n_steps}min": ranked},
        })
        tp = results[-1]["top_pick_SIGNOLS"]
        print(f"  bar {results[-1]['bar_k_cst']}: valid {int(valid_k.sum())}/{C}; "
              f"top chain sum {tp['coin']} {tp[f'pred_{n_steps}min_pp_SIGNOLS']}pp (SIGNOLS) "
              f"/ {tp[f'pred_{n_steps}min_pp_OLS']}pp (OLS) [NOT a validated prediction]; "
              f"F7: {', '.join(f7_calls) or 'none'}; "
              f"C1C4 step-1 calls: {len(results[-1]['step1_calls_C1C4'])}", flush=True)

    out = {
        "predictor": "paper-multi/predictor/predict.py batch",
        "method": meta["method"],
        "train_window": meta["train_window"],
        "q90_train_step1_abspred_pp": round(q90, 4),
        "calibration": {"a_pp": round(cal_a, 4), "b": round(cal_b, 4)},
        "generated_at_utc": now.isoformat(),
        "bars": args.bars,
        "n_bars": B,
        "steps": n_steps,
        "horizon_chain_sums_validated": False,
        "horizon_chain_sums_note": ("Chain-sum 5/15/30/45/60-min predictions are "
            "NOT validated forecasts (backtest 2026-11-28: direction at chance, "
            "MAE 2-4x zero; three fixes refuted). The only validated predictions "
            "are the step-1 calls with the C1+C4 filter."),
        "top11_F7": pk.TOP11,
        "timings_s": timings,
        "step1_sanity_max_abs_chain_minus_direct":
            (None if s1_diff is None else round(s1_diff, 8)),
        "caveat": CAVEAT,
        "results": results,
    }
    stamp0 = datetime.fromtimestamp(stamps[0], timezone.utc).strftime("%Y%m%d-%H%M")
    stamp1 = datetime.fromtimestamp(stamps[-1], timezone.utc).strftime("%Y%m%d-%H%M")
    fn = os.path.join(args.out, f"batch_{stamp0}_{stamp1}_{n_steps}step.json")
    with open(fn, "w") as fh:
        json.dump(out, fh, indent=1)
    timings["total_s"] = round(time.time() - t_start, 2)
    print(f"\nTOTAL: {timings['total_s']}s for {B} bars x {n_steps} steps "
          f"({B * n_steps} chain-steps, {C} coins)  (timings: {timings})")
    print(f"wrote {fn}")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", nargs="?", default="all",
                    choices=["all", "onestep", "chain", "batch"])
    ap.add_argument("--bar-k", default=None,
                    help="ISO UTC timestamp of bar k (reproduce a past bar; no fetch)")
    ap.add_argument("--bars", default=None,
                    help="batch mode only: 'START..END' ISO UTC (inclusive, "
                         "1-min grid) or a single ISO timestamp; one chain "
                         "per minute in the range, all in one process")
    ap.add_argument("--stride", type=int, default=1,
                    help="batch mode only: take every Nth minute in --bars "
                         "(default 1; 15 = one chain every 15 minutes)")
    ap.add_argument("--no-fetch", action="store_true",
                    help="skip the API gap update")
    ap.add_argument("--with-spots", action="store_true",
                    help="also fetch live spot prices (adds ~10s)")
    ap.add_argument("--cache", default=None,
                    help="cache npz to use (default: cache_1min.npz; "
                         "verify_cache_2026-11-28-1200.npz reproduces the "
                         "12:00 CST hour forecast from its frozen inputs)")
    ap.add_argument("--out", default=HERE, help="output directory")
    ap.add_argument("--steps", type=int, default=60,
                    help="chain steps (default 60 = 1 hour; 120 = 2 hours)")
    args = ap.parse_args()
    if args.mode == "batch":
        if not args.bars:
            ap.error("batch mode needs --bars START..END (or one timestamp)")
        return main_batch(args)
    t_start = time.time()
    timings = {}
    now = datetime.now(timezone.utc)
    now_ts = int(now.timestamp())

    # ---- 1. cache ----
    t0 = time.time()
    grid, closes, vols, syms = pk.load_cache(args.cache)
    timings["cache_load_s"] = round(time.time() - t0, 2)
    spots = {}
    cache_dirty = False
    if args.bar_k:
        # reproduce a past bar: k is fixed; the authoritative rewrite
        # covers the 60 min ending at k (exactly the window the
        # 12:00 CST hour forecast fetched and overwrote).
        k_ts = pk.ts(args.bar_k)
        k = int(np.searchsorted(grid, k_ts, side="right")) - 1
        if grid[k] != k_ts:
            print(f"bar-k {args.bar_k}: no grid bar at that minute "
                  f"(nearest {datetime.fromtimestamp(int(grid[k]), timezone.utc).isoformat()})")
        if not args.no_fetch:
            t0 = time.time()
            fetched = pk.fetch_window(syms, k_ts - pk.REWRITE_MIN * 60, k_ts)
            n_ch = pk.rewrite_window(grid, closes, vols, syms, fetched,
                                     k_ts - pk.REWRITE_MIN * 60, k_ts)
            timings["api_rewrite_s"] = round(time.time() - t0, 2)
            timings["api_rows_rewritten"] = int(n_ch)
            cache_dirty = n_ch > 0
    else:
        k = None
        if not args.no_fetch:
            t0 = time.time()
            grid, closes, vols = pk.extend_grid(grid, closes, vols, now_ts)
            n, spots = pk.update_cache_from_api(
                grid, closes, vols, syms, now_ts, verbose=False,
                fetch_spots=args.with_spots)
            timings["api_gap_fill_s"] = round(time.time() - t0, 2)
            timings["api_bars_merged"] = int(n)
            cache_dirty = n > 0
            # authoritative rewrite of the 60 min ending at now
            t0 = time.time()
            fetched = pk.fetch_window(syms, now_ts - pk.REWRITE_MIN * 60,
                                      now_ts)
            n_ch = pk.rewrite_window(grid, closes, vols, syms, fetched,
                                     now_ts - pk.REWRITE_MIN * 60, now_ts)
            timings["api_rewrite_s"] = round(time.time() - t0, 2)
            timings["api_rows_rewritten"] = int(n_ch)
            cache_dirty = cache_dirty or n_ch > 0
    if cache_dirty:
        t0 = time.time()
        pk.save_cache(grid, closes, vols, syms, args.cache)
        timings["cache_save_s"] = round(time.time() - t0, 2)

    # ---- 2. bar k ----
    C = len(syms)
    btc = syms.index("BTC")
    valid_full = np.isfinite(closes)
    if k is None:
        # choose on the full grid (same rule as hour_forecast_run.py)
        k, n_valid = pk.choose_bar_k(grid, valid_full, syms, now_ts)
    k_time = datetime.fromtimestamp(int(grid[k]), timezone.utc)
    print(f"bar k={k} at {k_time.isoformat()} "
          f"({(k_time.hour - 6) % 24:02d}:{k_time.minute:02d} CST)", flush=True)

    # ---- 3. tail features ----
    t0 = time.time()
    gH, f, validH, k_tail = tail_features(grid, closes, vols, syms, k, now_ts)
    timings["tail_features_s"] = round(time.time() - t0, 2)
    valid_k = validH[k_tail]
    excluded = [syms[j] for j in range(C) if not valid_k[j]]
    included = [j for j in range(C) if valid_k[j]]
    print(f"valid at k: {len(included)}/{C}; excluded: {excluded}", flush=True)

    # ---- 4. frozen weights ----
    sgn, ols, q90, cal_a, cal_b, meta = load_weights()
    feats = meta["features"]
    Xk = assemble_row(f, k_tail, feats)
    okk = np.isfinite(Xk).all(axis=1)
    step1_sg = np.full(C, np.nan)
    step1_ols = np.full(C, np.nan)
    step1_sg[okk] = h5.ridge_pred(sgn, Xk[okk])
    step1_ols[okk] = h5.ridge_pred(ols, Xk[okk])
    print(f"step-1 finite: {int(okk.sum())}/{C}; "
          f"q90={q90:.4f}pp; calib a={cal_a:.4f} b={cal_b:.4f}", flush=True)

    # ---- 5. selective rule (AGREE_OPP_TOP10 + F7) ----
    boardR = f["boardR"][k_tail]
    r1 = f["r1"][k_tail]
    agree = (np.isfinite(step1_sg) & np.isfinite(boardR) &
             (np.sign(step1_sg) == np.sign(boardR)))
    opp = (np.isfinite(boardR) & np.isfinite(r1) &
           (boardR != 0) & (r1 != 0) & (np.sign(boardR) != np.sign(r1)))
    top = np.abs(step1_sg) >= q90
    sel_base = agree & opp & top
    top11_idx = {syms.index(s) for s in pk.TOP11 if s in syms}
    sel_f7 = sel_base & np.isin(np.arange(C), list(top11_idx))
    cal = cal_a + cal_b * step1_sg
    call_c1c4 = step1_call_mask(step1_ols, boardR, syms, meta)

    rows = []
    for j, s in enumerate(syms):
        rows.append({
            "coin": s,
            "included_at_k": bool(valid_k[j]),
            "step1_pred_pp_SIGNOLS": (round(float(step1_sg[j]), 4)
                                      if np.isfinite(step1_sg[j]) else None),
            "step1_pred_pp_OLS": (round(float(step1_ols[j]), 4)
                                  if np.isfinite(step1_ols[j]) else None),
            "boardR_pp": (round(float(boardR[j]), 4)
                          if np.isfinite(boardR[j]) else None),
            "r1_pp": (round(float(r1[j]), 4)
                      if np.isfinite(r1[j]) else None),
            "selective_AGREE_OPP_TOP10": bool(sel_base[j]),
            "selective_F7": bool(sel_f7[j]),
            "step1_call_C1C4": bool(call_c1c4[j]),
            "calibrated_pred_pp": (round(float(cal[j]), 4)
                                   if bool(sel_f7[j]) and np.isfinite(cal[j])
                                   else None),
            "live_spot_price": spots.get(s),
        })

    out = {
        "predictor": "paper-multi/predictor/predict.py (fast path)",
        "method": meta["method"],
        "train_window": meta["train_window"],
        "q90_train_step1_abspred_pp": round(q90, 4),
        "calibration": {"a_pp": round(cal_a, 4), "b": round(cal_b, 4)},
        "generated_at_utc": now.isoformat(),
        "forecast_start_bar_k_utc": k_time.isoformat(),
        "forecast_start_bar_k_cst": (k_time - timedelta(hours=6)).strftime(
            "%Y-%m-%d %H:%M:%S CST"),
        "excluded_at_k": excluded,
        "top11_F7": pk.TOP11,
        "step1_calls_C1C4": [syms[j] for j in range(C) if call_c1c4[j]],
        "horizon_chain_sums_validated": False,
        "horizon_chain_sums_note": ("Chain-sum 5/15/30/45/60-min predictions are "
            "NOT validated forecasts (backtest 2026-11-28: direction at chance, "
            "MAE 2-4x zero; three fixes refuted). The only validated predictions "
            "are the step-1 calls with the C1+C4 filter."),
        "timings_s": timings,
        "caveat": CAVEAT,
        "onestep": rows,
    }

    # ---- 6. chain mode ----
    if args.mode in ("all", "chain"):
        n_steps = args.steps
        t0 = time.time()
        R = f["R"].astype(np.float64)
        ks = np.array([k_tail])
        hist_idx = ks[:, None] - np.arange(HIST - 1, -1, -1)[None, :]
        Rmat = R[hist_idx]
        frozen_names = ["prior30", "logvolratio", "rangePos30", "rangePos90",
                        "dd30", "ret7d", "pres", "gap_bars", "mins_since_move",
                        "last_moved_R", "rank_prior30", "ret30d", "meanrev30",
                        "meanrev7"]
        frozen = {nm: f[nm][ks] for nm in frozen_names}
        chain = Chain(Rmat, btc, C,
                      e6_init=f["ewma6"][ks], e24_init=f["ewma24"][ks],
                      btc_e6_init=f["btc_ewma6"][ks][:, 0])
        pred_sg = np.full((n_steps, C), np.nan)
        pred_ols = np.full((n_steps, C), np.nan)
        clip_hits = []
        # step-1 sanity: chain step 1 must equal the direct 1m model
        step1_direct = step1_sg.copy()
        for s in range(n_steps):
            t_s = gH[ks] + s * 60
            hrs = (t_s // 3600) % 24
            hour_sin = np.sin(2 * np.pi * hrs / 24.0)
            hour_cos = np.cos(2 * np.pi * hrs / 24.0)
            session = ((hrs >= 13) & (hrs < 16)).astype(float)
            feats_c = chain.features(frozen, hour_sin, hour_cos, session)
            X = np.column_stack([feats_c[ft].reshape(-1) for ft in feats])
            ok = np.isfinite(X).all(axis=1)
            ps = np.full(X.shape[0], np.nan)
            po = np.full(X.shape[0], np.nan)
            ps[ok] = h5.ridge_pred(sgn, X[ok])
            po[ok] = h5.ridge_pred(ols, X[ok])
            fin = np.isfinite(ps)
            if fin.any():
                n_clip = int((np.abs(ps[fin]) > CLIP_PP).sum())
                if n_clip:
                    clip_hits.append({"step": s + 1, "n_clipped": n_clip,
                                      "raw_max_abs_pp": round(float(np.nanmax(np.abs(ps))), 3)})
            ps_c = np.clip(ps, -CLIP_PP, CLIP_PP)
            po_c = np.clip(po, -CLIP_PP, CLIP_PP)
            pred_sg[s, :] = ps_c
            pred_ols[s, :] = po_c
            chain.advance(ps_c.reshape(1, C))
        timings["chain_steps_s"] = round(time.time() - t0, 2)
        if n_steps == 60:
            timings["chain_60_steps_s"] = timings["chain_steps_s"]
        s1_diff = float(np.nanmax(np.abs(pred_sg[0] - step1_direct))) \
            if np.isfinite(pred_sg[0]).any() else None
        print(f"chain done; step-1 sanity max |chain-direct| = {s1_diff}",
              flush=True)
        sumN_sg = np.nansum(pred_sg, axis=0)
        sumN_ols = np.nansum(pred_ols, axis=0)
        finiteN = np.isfinite(pred_sg).all(axis=0)
        finiteN_ols = np.isfinite(pred_ols).all(axis=0)
        for j, s in enumerate(syms):
            rows[j][f"pred_{n_steps}min_pp_SIGNOLS"] = (
                round(float(sumN_sg[j]), 4) if finiteN[j] else None)
            rows[j][f"pred_{n_steps}min_pp_OLS"] = (
                round(float(sumN_ols[j]), 4) if finiteN_ols[j] else None)
            if n_steps == 60:
                rows[j]["pred_60min_pp_SIGNOLS"] = rows[j][f"pred_{n_steps}min_pp_SIGNOLS"]
                rows[j]["pred_60min_pp_OLS"] = rows[j][f"pred_{n_steps}min_pp_OLS"]
            rows[j]["pred_5min_pp_SIGNOLS"] = (
                round(float(np.nansum(pred_sg[:5, j])), 4)
                if np.isfinite(pred_sg[:5, j]).all() else None)
            rows[j]["pred_15min_pp_SIGNOLS"] = (
                round(float(np.nansum(pred_sg[:15, j])), 4)
                if np.isfinite(pred_sg[:15, j]).all() else None)
            rows[j]["pred_30min_pp_SIGNOLS"] = (
                round(float(np.nansum(pred_sg[:30, j])), 4)
                if np.isfinite(pred_sg[:30, j]).all() else None)
            rows[j]["pred_45min_pp_SIGNOLS"] = (
                round(float(np.nansum(pred_sg[:45, j])), 4)
                if np.isfinite(pred_sg[:45, j]).all() else None)
        ranked = sorted(
            [r for r in rows if r.get(f"pred_{n_steps}min_pp_SIGNOLS") is not None],
            key=lambda r: -r[f"pred_{n_steps}min_pp_SIGNOLS"])
        out["chain"] = {
            "steps": n_steps, "clip_pp": CLIP_PP,
            "step1_sanity_max_abs_chain_minus_direct":
                (None if s1_diff is None else round(s1_diff, 8)),
            "clip_hits": clip_hits,
            f"ranked_{n_steps}min": ranked,
        }
        if n_steps == 60:
            out["chain"]["ranked_60min"] = ranked
        out["timings_s"] = timings
    else:
        ranked = None

    # ---- 7. write + print ----
    stamp = k_time.strftime("%Y%m%d-%H%M")
    fn = os.path.join(args.out, f"predict_{stamp}.json")
    with open(fn, "w") as fh:
        json.dump(out, fh, indent=1)
    timings["total_s"] = round(time.time() - t_start, 2)
    print(f"\nTOTAL: {timings['total_s']}s  (timings: {timings})")
    print("1-STEP (SIGNOLS), top 5 by predicted return:")
    for r in sorted([r for r in rows if r["step1_pred_pp_SIGNOLS"] is not None],
                    key=lambda r: -r["step1_pred_pp_SIGNOLS"])[:5]:
        print(f"  {r['coin']}: {r['step1_pred_pp_SIGNOLS']}pp "
              f"(OLS {r['step1_pred_pp_OLS']})")
    sel_rows = [r for r in rows if r["selective_F7"]]
    print(f"SELECTIVE F7 calls: {len(sel_rows)} "
          f"({', '.join(r['coin'] + ' ' + str(r['calibrated_pred_pp']) + 'pp' for r in sel_rows) or 'none'})")
    if ranked:
        print(f"{n_steps}-MIN CHAIN (SIGNOLS sum), top 5:")
        for r in ranked[:5]:
            print(f"  {r['coin']}: {r[f'pred_{n_steps}min_pp_SIGNOLS']}pp "
                  f"(step1 {r['step1_pred_pp_SIGNOLS']}, "
                  f"first5 {r['pred_5min_pp_SIGNOLS']}, "
                  f"first15 {r['pred_15min_pp_SIGNOLS']})")
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
