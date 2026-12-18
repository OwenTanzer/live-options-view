#!/usr/bin/env python3
"""One-time fit of the frozen predictor weights (paper-multi/predictor/).

Fits SIGNOLS_pat4 + OLS_pat4 (ridge lam=10, 53 PAT4 features) on the
FINAL2 train window 2026-10-01..2026-11-11 and saves weights.npz +
weights.json. Run once; predict.py NEVER refits.

WHY FULL-GRID (not the tail slice): the fit must reproduce the
2026-11-28 12:00 CST hour forecast's fit bit-for-bit. The tail slice
(95 days) gives a fit that differs by TWO train rows out of 1,106,206
(1,106,206 vs 1,106,204) — enough to shift the SIGNOLS weights by up to
6.9e-04, which the 60-step chain compounds into a 0.0016pp error in the
60-min sums. The full-grid fit with valid=validH is the exact code path
hour_forecast_run.py used (build_hbars -> compute_features(valid=validH)
-> cut to 2026-08-01 -> assemble on the FINAL2 window -> ridge_fit),
so the saved weights are identical to that fit. Cost: ~35s once.

Also saves: q90 = 0.9-quantile of |step-1 SIGNOLS pred| on the finite
train rows (the selective rule's threshold), and the base-cell
calibration (linear a + b*pred, train-fitted on the AGREE_OPP_TOP10
selective rows, same procedure as wf6_selective.py's calib_report).
The F7 cell uses the SAME (a, b) as the base cell (round-6 procedure).

Inputs: the predictor cache (cache_1min.npz). The fit only touches
rows 2026-10-01..2026-11-11; the script asserts those rows are
identical to the frozen hour-forecast cache
(verify_cache_2026-11-28-1200.npz), so the weights reproduce the
forecast even though the live cache's recent bars differ.
"""
import json, os, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
R3 = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/method-refinement-2026-11-28-round3"
R7 = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/method-refinement-2026-11-28-round7"
sys.path.insert(0, HERE)
sys.path.insert(0, R3)
sys.path.insert(0, R7)
import pklib as pk
import wf_harness5 as h5

LAM = 10.0  # ridge lambda, rounds 1-7 (wf10_recursive.LAM)
CUT = "2026-08-01T00:00:00Z"
TR0, TR1 = "2026-10-01T00:00:00Z", "2026-11-11T00:00:00Z"


def main():
    t_start = time.time()
    grid, closes, vols, syms = pk.load_cache()
    print(f"cache loaded: {time.time() - t_start:.1f}s", flush=True)

    # sanity: train-window rows must match the frozen hour-forecast cache
    fz = os.path.join(HERE, "verify_cache_2026-11-28-1200.npz")
    if os.path.exists(fz):
        zg = np.load(fz)
        gf, cf, vf = zg["grid"], zg["closes"], zg["vols"]
        lo = int(np.searchsorted(grid, pk.ts(TR0)))
        hi = int(np.searchsorted(grid, pk.ts(TR1)))
        lof = int(np.searchsorted(gf, pk.ts(TR0)))
        hif = int(np.searchsorted(gf, pk.ts(TR1)))
        dc = np.nanmax(np.abs(closes[lo:hi] - cf[lof:hif]))
        dv = np.nanmax(np.abs(vols[lo:hi] - vf[lof:hif]))
        print(f"train-window data vs frozen cache: max|dclose|={dc} "
              f"max|dvol|={dv}", flush=True)
        assert dc == 0.0 and dv == 0.0, "train-window data differs from frozen cache"

    # full-grid features, exactly as hour_forecast_run.py
    t0 = time.time()
    gH, closesH, volsH, validH = h5.build_hbars(grid, closes, vols, 1)
    f = h5.compute_features(gH, closesH, volsH, syms, 1, valid=validH)
    print(f"full-grid features: {time.time() - t0:.1f}s", flush=True)
    keep = gH >= pk.ts(CUT)
    gH = gH[keep]
    for _k in list(f.keys()):
        f[_k] = f[_k][keep]
    validH = validH[keep]
    del closes, vols, closesH, volsH

    tr_rows = h5.window_rows(gH, pk.ts(TR0), pk.ts(TR1))
    tr_rows = tr_rows[tr_rows + 1 < len(gH)]
    t0 = time.time()
    Xtr, ytr, _, _ = h5.assemble(f, tr_rows, h5.FEATS_PAT4)
    oktr = h5.finite_rows(Xtr, ytr)
    print(f"train rows: {int(oktr.sum())} (FINAL2 window {TR0}..{TR1})",
          flush=True)
    sgn = h5.ridge_fit(Xtr[oktr], np.sign(ytr[oktr]), lam=LAM)
    ols = h5.ridge_fit(Xtr[oktr], ytr[oktr], lam=LAM)
    print(f"ridge fits: {time.time() - t0:.1f}s", flush=True)

    # q90 threshold (hour_forecast_run.py's exact computation)
    pred_tr = h5.ridge_pred(sgn, Xtr[oktr])
    q90 = float(np.quantile(np.abs(pred_tr[np.isfinite(pred_tr)]), 0.9))

    # base-cell calibration: linear a + b*pred on the AGREE_OPP_TOP10
    # selective rows of the train set (wf6_selective.py calib_report).
    # assemble() tiles coins per row, so f[..][tr_rows].reshape(-1)
    # aligns with Xtr's rows exactly.
    b = f["boardR"][tr_rows].reshape(-1)[oktr]
    r = f["r1"][tr_rows].reshape(-1)[oktr]
    sel = (np.isfinite(pred_tr) & np.isfinite(b) & np.isfinite(r) &
           (np.sign(pred_tr) == np.sign(b)) & (b != 0) & (r != 0) &
           (np.sign(b) != np.sign(r)) & (np.abs(pred_tr) >= q90))
    A = np.column_stack([np.ones(int(sel.sum())), pred_tr[sel]])
    coef, *_ = np.linalg.lstsq(A, ytr[oktr][sel], rcond=None)
    cal_a, cal_b = float(coef[0]), float(coef[1])
    print(f"q90 train |step-1 pred| = {q90:.4f} pp; calibration "
          f"a={cal_a:.4f} b={cal_b:.4f} on n={int(sel.sum())} train "
          f"selective rows", flush=True)

    np.savez(pk.WEIGHTS_NPZ,
             sgn_mu=sgn["mu"], sgn_sd=sgn["sd"], sgn_ym=sgn["ym"],
             sgn_w=sgn["w"],
             ols_mu=ols["mu"], ols_sd=ols["sd"], ols_ym=ols["ym"],
             ols_w=ols["w"],
             q90=q90, calib_a=cal_a, calib_b=cal_b)
    meta = {
        "method": "SIGNOLS_pat4 + OLS_pat4, ridge lam=10, 53 PAT4 features "
                  "(rounds 1-7, patterns_lessons.json v11)",
        "train_window": f"{TR0}..{TR1} (FINAL2)",
        "features": list(h5.FEATS_PAT4),
        "feature_cut": CUT,
        "train_n_finite": int(oktr.sum()),
        "q90_train_step1_abspred_pp": q90,
        "calibration": {"a_pp": cal_a, "b": cal_b,
                        "n_train_selective": int(sel.sum()),
                        "procedure": "linear lstsq on AGREE_OPP_TOP10 "
                                     "train selective rows (round-4/6)"},
        "top11_F7": pk.TOP11,
        "fit": "full-grid features, valid=validH — identical code path to "
               "hour_forecast_run.py (2026-11-28 12:00 CST forecast)",
    }
    with open(pk.WEIGHTS_JSON, "w") as fh:
        json.dump(meta, fh, indent=1)
    print(f"wrote {pk.WEIGHTS_NPZ} and {pk.WEIGHTS_JSON}")
    print(f"TOTAL build_weights time: {time.time() - t_start:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
