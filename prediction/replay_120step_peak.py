#!/usr/bin/env python3
"""Replay the 120-step chain from bar k 2026-11-28T19:16:00Z (13:16 CST)
and record the FULL per-step OLS prediction path per coin, so the
predicted PEAK cumulative return inside the 2-hour window can be read
off — not just the step-120 endpoint.

Mirrors predict.py's chain loop exactly (same tail features, same frozen
weights, same Chain advance on clipped SIGNOLS predictions). NO API
fetch: the cache is used as it stands (the original 2h run saved it
after its authoritative rewrite). Endpoint OLS sums are compared against
the saved predict_20261128-1916.json; they must match within 1e-4, or
the replay is not the same forecast and the mismatch is reported, not
papered over.

Output: replay_120step_peak_20261128-1916.json (per-coin peak table +
verification) in this folder.
"""
import json, os, sys
from datetime import datetime, timezone, timedelta
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
R3 = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/method-refinement-2026-11-28-round3"
R7 = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/method-refinement-2026-11-28-round7"
sys.path.insert(0, HERE)
sys.path.insert(0, R3)
sys.path.insert(0, R7)
import pklib as pk
import predict as pr
import wf_harness5 as h5
from wf10_recursive import Chain, HIST, CLIP_PP

K_TS = pk.ts("2026-11-28T19:16:00Z")
N_STEPS = 120
SAVED = os.path.join(HERE, "predict_20261128-1916.json")
OUT = os.path.join(HERE, "replay_120step_peak_20261128-1916.json")


def main():
    grid, closes, vols, syms = pk.load_cache()
    C = len(syms)
    btc = syms.index("BTC")
    k = int(np.searchsorted(grid, K_TS, side="right")) - 1
    assert int(grid[k]) == K_TS, f"no grid bar at {K_TS}"
    k_time = datetime.fromtimestamp(int(grid[k]), timezone.utc)
    print(f"bar k={k} at {k_time.isoformat()} (13:16 CST)", flush=True)

    gH, f, validH, k_tail = pr.tail_features(grid, closes, vols, syms, k, K_TS)
    sgn, ols, q90, cal_a, cal_b, meta = pr.load_weights()
    feats = meta["features"]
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
    pred_sg = np.full((N_STEPS, C), np.nan)
    pred_ols = np.full((N_STEPS, C), np.nan)
    for s in range(N_STEPS):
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
        ps_c = np.clip(ps, -CLIP_PP, CLIP_PP)
        po_c = np.clip(po, -CLIP_PP, CLIP_PP)
        pred_sg[s, :] = ps_c
        pred_ols[s, :] = po_c
        chain.advance(ps_c.reshape(1, C))
    print("chain done", flush=True)

    # --- verification: endpoint sums vs the saved forecast ---
    saved = json.load(open(SAVED))
    saved_ranked = {r["coin"]: r["pred_120min_pp_OLS"]
                    for r in saved["chain"]["ranked_120min"]}
    sum_ols = np.nansum(pred_ols, axis=0)
    sum_sg = np.nansum(pred_sg, axis=0)
    diffs = {}
    for j, s in enumerate(syms):
        if s in saved_ranked and np.isfinite(sum_ols[j]):
            diffs[s] = abs(float(sum_ols[j]) - saved_ranked[s])
    max_diff = max(diffs.values()) if diffs else None
    print(f"endpoint OLS sums vs saved: n={len(diffs)} max|diff|={max_diff}",
          flush=True)

    # --- peak of the cumulative OLS path ---
    cum_ols = np.cumsum(np.where(np.isfinite(pred_ols), pred_ols, 0.0), axis=0)
    finite_all = np.isfinite(pred_ols).all(axis=0)
    peak_rows = []
    for j, s in enumerate(syms):
        if not finite_all[j]:
            continue
        path = cum_ols[:, j]
        pk_step = int(np.argmax(path)) + 1  # 1-based step
        peak_rows.append({
            "coin": s,
            "peak_cum_ols_pp": round(float(path[pk_step - 1]), 4),
            "peak_step": pk_step,
            "peak_time_cst": (k_time + timedelta(minutes=pk_step)
                              ).strftime("%H:%M CST"),
            "endpoint_ols_pp": round(float(sum_ols[j]), 4),
            "endpoint_signols": round(float(sum_sg[j]), 4),
            "peak_cum_signols": round(float(np.max(np.cumsum(pred_sg[:, j]))), 4),
        })
    peak_rows.sort(key=lambda r: -r["peak_cum_ols_pp"])
    out = {
        "replay": "120-step chain from bar k 2026-11-28T19:16:00Z, full per-step OLS path",
        "method": "SIGNOLS_pat4/OLS_pat4, ridge lam=10, 53 PAT4, frozen weights FINAL2 train 2026-10-01..2026-11-11; no API fetch; cache as it stands",
        "bar_k_utc": k_time.isoformat(),
        "window_cst": ["2026-11-28 13:17:00 CST", "2026-11-28 15:16:00 CST"],
        "verification_vs_saved_predict_20261128-1916": {
            "n_coins_compared": len(diffs),
            "max_abs_diff_pp": (None if max_diff is None else round(float(max_diff), 6)),
            "tolerance_pp": 1e-4,
            "match": bool(max_diff is not None and max_diff <= 1e-4),
        },
        "threshold_pp": 2.5,
        "qualifiers_peak_ge_2_5pp": [r for r in peak_rows if r["peak_cum_ols_pp"] >= 2.5],
        "peak_table": peak_rows,
        "caveat": ("Round 7 backtest: the recursive chain dies at step 2 — step-1 "
                   "direction 52.2-52.5%, step 2 47.1-47.5% (at chance), corr ~0.000 "
                   "from step 2, chained MAE balloons (step 60: 0.274pp vs 0.077 for "
                   "predicting nothing). A peak-of-path over 120 steps compounds 120 "
                   "steps of noise, so the predicted peak is even less reliable than "
                   "the endpoint. SIGNOLS sums are sign-scale units, not pp."),
    }
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1)
    print(f"wrote {OUT}")
    print("TOP 5 predicted peaks (cumulative OLS pp):")
    for r in peak_rows[:5]:
        print(f"  {r['coin']}: peak {r['peak_cum_ols_pp']}pp at step {r['peak_step']} "
              f"({r['peak_time_cst']}), endpoint {r['endpoint_ols_pp']}pp")
    print(f"qualifiers >= 2.5pp: {len(out['qualifiers_peak_ge_2_5pp'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
