#!/usr/bin/env python3
"""Direct 120-minute predictions (H=120) with the harness OLS_pat4 method.

One direct jump to 2 hours, NOT 120 chained 1-minute steps. This is the
other estimate Cian asked for alongside the 120-step recursive chain
(2026-11-28 13:20 CST).

Method (exactly the refinement-harness direct-horizon method, rounds 1-7):
  * build 120-min bars from the 1-min cache (h5.build_hbars, clock-aligned
    2-hour bars), compute the 53 PAT4 features on that grid
    (h5.compute_features, past-only), fit OLS_pat4 + SIGNOLS_pat4 with
    ridge lam=10 on the FINAL2 train window 2026-10-01..2026-11-11
    (train only, never refit per run beyond this script's own fit),
  * predict the return over the NEXT 120-min bar from the latest complete
    bar k.

Window honesty: the 120-min bars close on even UTC hours, so the latest
complete bar ends 18:00 UTC (12:00 CST) and the direct forecast covers
12:00-14:00 CST. That is NOT the same window as the 120-step chain
(~13:16-15:16 CST from its 13:16 bar k). The two estimates cover
different two hours; compare them as different estimates, not as two
views of the same window.

Caveat (rounds 1-7): no variant robustly beats predicting no change;
the direct model's predictions are small and the backtest says the
120-min number is not a reliable prediction either. A backtest sanity
check on the FINAL2 test window (2026-11-11..2026-11-28) is printed and
recorded below so the direct H=120 skill is a number, not a claim.
"""
import json, os, sys, time
from datetime import datetime, timezone, timedelta
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
R3 = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/method-refinement-2026-11-28-round3"
sys.path.insert(0, HERE)
sys.path.insert(0, R3)
import pklib as pk
import wf_harness5 as h5

H = 120
LAM = 10.0
TR0, TR1 = h5.ts("2026-10-01T00:00:00Z"), h5.ts("2026-11-11T00:00:00Z")
TE0, TE1 = h5.ts("2026-11-11T00:00:00Z"), h5.ts("2026-11-28T00:00:00Z")


def main():
    t_start = time.time()
    now = datetime.now(timezone.utc)
    grid, closes, vols, syms = pk.load_cache()
    print(f"cache: {len(grid)} rows x {len(syms)} coins; "
          f"last 1-min bar {datetime.fromtimestamp(int(grid[-1]), timezone.utc).isoformat()}", flush=True)
    t0 = time.time()
    gH, closesH, volsH, validH = h5.build_hbars(grid, closes, vols, H)
    print(f"build_hbars H={H}: {len(gH)} bars in {time.time() - t0:.1f}s; "
          f"last bar {datetime.fromtimestamp(int(gH[-1]), timezone.utc).isoformat()}", flush=True)
    t0 = time.time()
    f = h5.compute_features(gH, closesH, volsH, syms, H, valid=validH)
    print(f"compute_features H={H}: {time.time() - t0:.1f}s", flush=True)
    # cut to 2026-09-01 like evaluate_horizon (bit-identical window values)
    cut = h5.ts("2026-09-01T00:00:00Z")
    keep = gH >= cut
    gH = gH[keep]
    validH = validH[keep]
    for _k in list(f.keys()):
        f[_k] = f[_k][keep]
    del closesH, volsH
    feats = h5.FEATS_PAT4
    print(f"FEATS_PAT4 n={len(feats)}", flush=True)
    with open(pk.WEIGHTS_JSON) as fh:
        wmeta = json.load(fh)
    print(f"predictor frozen weights features n={len(wmeta['features'])}; "
          f"identical to FEATS_PAT4: {wmeta['features'] == feats}", flush=True)

    # ---- fit on FINAL2 train window ----
    tr_rows = h5.window_rows(gH, TR0, TR1)
    tr_rows = tr_rows[tr_rows + 1 < len(gH)]
    Xtr, ytr, _, _ = h5.assemble(f, tr_rows, feats)
    oktr = h5.finite_rows(Xtr, ytr)
    ols = h5.ridge_fit(Xtr[oktr], ytr[oktr], lam=LAM)
    sgn = h5.ridge_fit(Xtr[oktr], np.sign(ytr[oktr]), lam=LAM)
    print(f"train rows finite: {int(oktr.sum())} of {len(ytr)} "
          f"(FINAL2 2026-10-01..2026-11-11)", flush=True)

    # ---- backtest sanity on FINAL2 test window ----
    te_rows = h5.window_rows(gH, TE0, TE1)
    te_rows = te_rows[te_rows + 1 < len(gH)]
    Xte, yte, _, _ = h5.assemble(f, te_rows, feats)
    okte = h5.finite_rows(Xte, yte)
    pred_te = np.full(len(yte), np.nan)
    pred_te[okte] = h5.ridge_pred(ols, Xte[okte])
    ok = np.isfinite(pred_te) & np.isfinite(yte)
    p, a = pred_te[ok], yte[ok]
    direction = float((np.sign(p) == np.sign(a)).mean() * 100)
    mae = float(np.mean(np.abs(p - a)))
    zero_mae = float(np.mean(np.abs(a)))
    corr = float(np.corrcoef(p, a)[0, 1]) if len(p) > 2 else None
    sanity = {
        "test_window": "2026-11-11T00:00:00Z..2026-11-28T00:00:00Z (FINAL2)",
        "n_scored": int(ok.sum()),
        "direction_pct": round(direction, 2),
        "mae_pp": round(mae, 4),
        "zero_change_mae_pp": round(zero_mae, 4),
        "beats_zero_mae": bool(mae < zero_mae),
        "pred_actual_corr": (round(corr, 4) if corr is not None else None),
        "mean_pred_pp": round(float(np.mean(p)), 4),
        "mean_actual_pp": round(float(np.mean(a)), 4),
    }
    print(f"FINAL2 test: n={sanity['n_scored']} direction={direction:.2f}% "
          f"MAE={mae:.4f} vs zero {zero_mae:.4f} corr={corr:.4f}", flush=True)

    # ---- predict from the latest complete bar k ----
    # NOTE: the cache grid is extended to now+7d by design (pklib.extend_grid),
    # so the tail rows are NaN padding. Bar k is the latest H-bar at or
    # before the last real 1-min bar, NOT len(gH)-1.
    fin1 = np.where(np.isfinite(closes).any(axis=1))[0]
    last_real = int(grid[fin1[-1]])
    k = int(np.searchsorted(gH, last_real, side="right")) - 1
    k_time = datetime.fromtimestamp(int(gH[k]), timezone.utc)
    print(f"last real 1-min bar: "
          f"{datetime.fromtimestamp(last_real, timezone.utc).isoformat()}; "
          f"latest complete H-bar k={k}", flush=True)
    Xk, _, _, _ = h5.assemble(f, np.array([k]), feats)
    okk = np.isfinite(Xk).all(axis=1)
    pred_ols = np.full(len(syms), np.nan)
    pred_sg = np.full(len(syms), np.nan)
    pred_ols[okk] = h5.ridge_pred(ols, Xk[okk])
    pred_sg[okk] = h5.ridge_pred(sgn, Xk[okk])
    valid_k = validH[k]
    print(f"bar k={k} at {k_time.isoformat()} "
          f"({(k_time.hour - 6) % 24:02d}:{k_time.minute:02d} CST); "
          f"valid at k: {int(valid_k.sum())}/{len(syms)}; "
          f"step finite: {int(okk.sum())}/{len(syms)}", flush=True)
    print(f"forecast window (next 120-min bar): "
          f"{k_time.isoformat()} -> "
          f"{(k_time + timedelta(minutes=120)).isoformat()}", flush=True)

    rows = []
    for j, s in enumerate(syms):
        rows.append({
            "coin": s,
            "included_at_k": bool(valid_k[j]),
            "direct_120min_pred_pp_OLS": (round(float(pred_ols[j]), 4)
                                          if np.isfinite(pred_ols[j]) else None),
            "direct_120min_pred_SIGNOLS": (round(float(pred_sg[j]), 4)
                                           if np.isfinite(pred_sg[j]) else None),
        })
    ranked = sorted([r for r in rows
                     if r["direct_120min_pred_pp_OLS"] is not None],
                    key=lambda r: -r["direct_120min_pred_pp_OLS"])
    out = {
        "method": "direct H=120 OLS_pat4 + SIGNOLS_pat4, ridge lam=10, "
                  "53 PAT4 features, harness build_hbars/compute_features, "
                  "fitted on FINAL2 train 2026-10-01..2026-11-11",
        "generated_at_utc": now.isoformat(),
        "forecast_bar_k_utc": k_time.isoformat(),
        "forecast_bar_k_cst": (k_time - timedelta(hours=6)).strftime("%Y-%m-%d %H:%M:%S CST"),
        "forecast_window_utc": [k_time.isoformat(),
                                (k_time + timedelta(minutes=120)).isoformat()],
        "forecast_window_cst": [(k_time - timedelta(hours=6)).strftime("%Y-%m-%d %H:%M:%S CST"),
                                (k_time + timedelta(minutes=120) - timedelta(hours=6)).strftime("%Y-%m-%d %H:%M:%S CST")],
        "train_n_finite": int(oktr.sum()),
        "backtest_sanity_FINAL2_test": sanity,
        "ranked_direct_120min_OLS": ranked,
        "all_coins": rows,
        "caveat": ("Direct H=120 OLS_pat4 fitted on FINAL2 train; no variant "
                   "robustly beats predicting no change in the backtest. "
                   "This 120-min number is the model's output, not a reliable "
                   "prediction. SIGNOLS values are sign-scale units, not pp."),
    }
    fn = os.path.join(HERE, "direct_120min_20261128-1320.json")
    with open(fn, "w") as fh:
        json.dump(out, fh, indent=1)
    print(f"\nTOTAL: {time.time() - t_start:.1f}s")
    print("DIRECT 120-MIN (OLS), top 8:")
    for r in ranked[:8]:
        print(f"  {r['coin']}: OLS {r['direct_120min_pred_pp_OLS']}pp "
              f"(SIGNOLS {r['direct_120min_pred_SIGNOLS']})")
    print("DIRECT >= +2.5pp:",
          [r['coin'] for r in ranked
           if r['direct_120min_pred_pp_OLS'] >= 2.5] or "none")
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
