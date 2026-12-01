#!/usr/bin/env python3
"""Direct 60-minute predictions (H=60) with the harness OLS_pat4 method,
for the SAME hour as the 60x1-min chain forecast (bar k 12:00 CST /
18:00 UTC, window 12:01-13:00 CST, 2026-11-28).

One direct jump from 12:00 to 13:00, NOT 60 chained 1-minute steps.
Head-to-head with the chain, scored on the SAME actuals (reused from
hour_forecast_2026-11-28-1203_comparison_final.json, not recomputed).

Method (exactly the refinement-harness direct-horizon method, rounds 1-7):
  * build 60-min bars from the 1-min cache (h5.build_hbars, clock-aligned
    hour bars), compute the 53 PAT4 features on that grid
    (h5.compute_features, past-only), fit OLS_pat4 + SIGNOLS_pat4 with
    ridge lam=10 on the FINAL2 train window 2026-10-01..2026-11-11
    (train only, never refit on the forecast hour),
  * predict the return over the NEXT 60-min bar from bar k = the hour bar
    ending 18:00 UTC (gH[k] == 2026-11-28T17:00:00Z, the bar 17:00->18:00).

Caveat (rounds 1-7): no variant robustly beats predicting no change;
round 1's direct 60m held-out direction was 53.2%; the direct H=120 run
scored 51.1% direction on FINAL2 with MAE 0.9546pp vs 0.9440pp for zero.
This 60-min number is the model's output, not a reliable prediction.
A backtest sanity check on the FINAL2 test window (2026-11-11..2026-11-28)
is printed and recorded below so the direct H=60 skill is a number.
"""
import json, os, sys, time
from datetime import datetime, timezone, timedelta
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
R3 = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/method-refinement-2026-11-28-round3"
R7 = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/method-refinement-2026-11-28-round7"
sys.path.insert(0, HERE)
sys.path.insert(0, R3)
import pklib as pk
import wf_harness5 as h5

H = 60
LAM = 10.0
TR0, TR1 = h5.ts("2026-10-01T00:00:00Z"), h5.ts("2026-11-11T00:00:00Z")
TE0, TE1 = h5.ts("2026-11-11T00:00:00Z"), h5.ts("2026-11-28T00:00:00Z")
BAR_K_START = h5.ts("2026-11-28T17:00:00Z")  # hour bar 17:00->18:00 UTC


def spearman(x, y):
    """Spearman rank correlation with average ranks for ties."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    def rank(a):
        order = np.argsort(a, kind="mergesort")
        r = np.empty(len(a), dtype=float)
        r[order] = np.arange(len(a))
        _, inv, counts = np.unique(a, return_inverse=True, return_counts=True)
        sums = np.zeros(len(counts))
        np.add.at(sums, inv, r)
        avg = sums / counts
        return avg[inv]
    rx, ry = rank(x), rank(y)
    if np.std(rx) == 0 or np.std(ry) == 0:
        return None
    return float(np.corrcoef(rx, ry)[0, 1])


def score(pred, act):
    """Plain-sign direction, MAE vs zero-change MAE, Spearman. pred/act: aligned lists."""
    p = np.array(pred, dtype=float)
    a = np.array(act, dtype=float)
    ok = np.isfinite(p) & np.isfinite(a)
    p, a = p[ok], a[ok]
    n = len(p)
    hits = int(((p > 0) & (a > 0) | (p < 0) & (a < 0)).sum())
    mae = float(np.mean(np.abs(p - a)))
    zero_mae = float(np.mean(np.abs(a)))
    return {
        "n": n,
        "direction": f"{hits}/{n} = {hits / n:.3f}" if n else None,
        "direction_pct": round(100.0 * hits / n, 1) if n else None,
        "mae_pp": round(mae, 4),
        "zero_change_mae_pp": round(zero_mae, 4),
        "beats_zero_mae": bool(mae < zero_mae),
        "spearman": (round(spearman(p, a), 3) if n > 2 else None),
    }


def main():
    t_start = time.time()
    now = datetime.now(timezone.utc)
    grid, closes, vols, syms = pk.load_cache()
    print(f"cache: {len(grid)} rows x {len(syms)} coins; "
          f"last 1-min bar {datetime.fromtimestamp(int(grid[-1]), timezone.utc).isoformat()}", flush=True)
    t0 = time.time()
    gH, closesH, volsH, validH = h5.build_hbars(grid, closes, vols, H)
    print(f"build_hbars H={H}: {len(gH)} bars in {time.time() - t0:.1f}s", flush=True)
    t0 = time.time()
    f = h5.compute_features(gH, closesH, volsH, syms, H, valid=validH)
    print(f"compute_features H={H}: {time.time() - t0:.1f}s", flush=True)
    cut = h5.ts("2026-09-01T00:00:00Z")
    keep = gH >= cut
    gH = gH[keep]
    validH = validH[keep]
    for _k in list(f.keys()):
        f[_k] = f[_k][keep]
    del closesH, volsH
    feats = h5.FEATS_PAT4
    print(f"FEATS_PAT4 n={len(feats)}", flush=True)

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

    # ---- predict from bar k = hour bar ending 18:00 UTC ----
    k_arr = np.where(gH == BAR_K_START)[0]
    assert len(k_arr) == 1, f"bar k not found: {k_arr}"
    k = int(k_arr[0])
    k_time = datetime.fromtimestamp(int(gH[k]), timezone.utc)
    print(f"bar k={k} at {k_time.isoformat()} (17:00->18:00 UTC = "
          f"11:00->12:00 CST); forecast window 18:00->19:00 UTC "
          f"(12:01-13:00 CST)", flush=True)
    Xk, _, _, _ = h5.assemble(f, np.array([k]), feats)
    okk = np.isfinite(Xk).all(axis=1)
    pred_ols = np.full(len(syms), np.nan)
    pred_sg = np.full(len(syms), np.nan)
    pred_ols[okk] = h5.ridge_pred(ols, Xk[okk])
    pred_sg[okk] = h5.ridge_pred(sgn, Xk[okk])
    valid_k = validH[k]
    print(f"valid at k: {int(valid_k.sum())}/{len(syms)}; "
          f"step finite: {int(okk.sum())}/{len(syms)}", flush=True)

    rows = []
    for j, s in enumerate(syms):
        rows.append({
            "coin": s,
            "included_at_k": bool(valid_k[j]),
            "direct_60min_pred_pp_OLS": (round(float(pred_ols[j]), 4)
                                         if np.isfinite(pred_ols[j]) else None),
            "direct_60min_pred_SIGNOLS": (round(float(pred_sg[j]), 4)
                                          if np.isfinite(pred_sg[j]) else None),
        })
    ranked = sorted([r for r in rows
                     if r["direct_60min_pred_pp_OLS"] is not None],
                    key=lambda r: -r["direct_60min_pred_pp_OLS"])

    # ---- head-to-head vs the chain, SAME actuals from the comparison JSON ----
    with open(os.path.join(R7, "hour_forecast_2026-11-28-1203_comparison_final.json")) as fh:
        comp = json.load(fh)
    actual = {r["coin"]: r["actual_60min_pp"] for r in comp["per_coin"]}
    chain = {r["coin"]: (r["pred_signols"], r["pred_ols_pp"]) for r in comp["per_coin"]}
    direct = {r["coin"]: (r["direct_60min_pred_SIGNOLS"], r["direct_60min_pred_pp_OLS"])
              for r in rows}
    coins = [c for c in sorted(set(actual) & set(direct)) if c in chain]
    print(f"\nhead-to-head on {len(coins)} coins (chain's ranked set)", flush=True)
    h2h_rows = []
    for c in coins:
        d_sg, d_ols = direct[c]
        c_sg, c_ols = chain[c]
        h2h_rows.append({
            "coin": c,
            "actual_60min_pp": round(actual[c], 4),
            "chain_pred_SIGNOLS": c_sg,
            "chain_pred_pp_OLS": c_ols,
            "direct_pred_SIGNOLS": d_sg,
            "direct_pred_pp_OLS": d_ols,
        })
    h2h = {
        "window": "2026-11-28 18:00->19:00 UTC (12:01-13:00 CST)",
        "n_coins": len(coins),
        "chain_SIGNOLS": score([r["chain_pred_SIGNOLS"] for r in h2h_rows],
                               [r["actual_60min_pp"] for r in h2h_rows]),
        "chain_OLS": score([r["chain_pred_pp_OLS"] for r in h2h_rows],
                           [r["actual_60min_pp"] for r in h2h_rows]),
        "direct_SIGNOLS": score([r["direct_pred_SIGNOLS"] for r in h2h_rows],
                                [r["actual_60min_pp"] for r in h2h_rows]),
        "direct_OLS": score([r["direct_pred_pp_OLS"] for r in h2h_rows],
                            [r["actual_60min_pp"] for r in h2h_rows]),
        "per_coin": h2h_rows,
    }
    for key in ("chain_SIGNOLS", "chain_OLS", "direct_SIGNOLS", "direct_OLS"):
        print(f"  {key}: {h2h[key]}", flush=True)

    out = {
        "method": "direct H=60 OLS_pat4 + SIGNOLS_pat4, ridge lam=10, "
                  "53 PAT4 features, harness build_hbars/compute_features, "
                  "fitted on FINAL2 train 2026-10-01..2026-11-11; "
                  "bar k = hour bar 17:00->18:00 UTC (same start as the chain)",
        "generated_at_utc": now.isoformat(),
        "forecast_bar_k_utc": k_time.isoformat(),
        "forecast_bar_k_cst": (k_time - timedelta(hours=6)).strftime("%Y-%m-%d %H:%M:%S CST"),
        "forecast_window_utc": [k_time.isoformat(),
                                (k_time + timedelta(minutes=60)).isoformat()],
        "forecast_window_cst": ["2026-11-28 12:00:00 CST", "2026-11-28 13:00:00 CST"],
        "train_n_finite": int(oktr.sum()),
        "backtest_sanity_FINAL2_test": sanity,
        "ranked_direct_60min_OLS": ranked,
        "all_coins": rows,
        "head_to_head_vs_chain": h2h,
        "caveat": ("Direct H=60 OLS_pat4 fitted on FINAL2 train; no variant "
                   "robustly beats predicting no change in the backtest. "
                   "n=21, one hour, a single draw. This 60-min number is the "
                   "model's output, not a reliable prediction. SIGNOLS values "
                   "are sign-scale units, not pp."),
    }
    fn = os.path.join(HERE, "direct_60min_20261128-1200.json")
    with open(fn, "w") as fh:
        json.dump(out, fh, indent=1)
    print(f"\nTOTAL: {time.time() - t_start:.1f}s")
    print("DIRECT 60-MIN (OLS), top 8:")
    for r in ranked[:8]:
        print(f"  {r['coin']}: OLS {r['direct_60min_pred_pp_OLS']}pp "
              f"(SIGNOLS {r['direct_60min_pred_SIGNOLS']})")
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
