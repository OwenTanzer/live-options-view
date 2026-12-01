#!/usr/bin/env python3
"""Test two fix candidates for the chain-sum horizon predictions, from
the saved backtest batch outputs (no new chains needed):

  1. C1+C4 gate: emit an H-min chain-sum prediction only when the
     step-1 C1+C4 call passes for that (bar, coin) — sign(OLS) ==
     sign(boardR) and train bar-presence >= 0.9. Score the gated
     subset vs the complement (control) on FINAL and FINAL2.
  2. Per-horizon calibration shrink: fit the slope b (regression of
     actual on pred, no intercept) per horizon/variant on FINAL,
     apply pred_cal = b * pred on FINAL2, and score. Direction cannot
     move under scaling, so this tests only the size leg — a shrink
     that passes MAE by shrinking toward zero is not a real fix
     unless direction is above 50%.

  python3 test_fixes_chains.py
"""
import json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pklib as pk
from backtest_chains import metrics, HORIZONS, VARIANTS

HERE = os.path.dirname(os.path.abspath(__file__))
BATCH = {
    "FINAL": ["backtest_chains/batch_20261101-0000_20261110-2200_60step.json"],
    "FINAL2": ["backtest_chains/batch_20261111-0000_20261119-2200_60step.json",
               "backtest_chains/batch_20261120-0000_20261128-2100_60step.json"],
}


def load_window(names, grid, closes, syms):
    """Return pred[(H, v)] (B, C), actual[H] (B, C), call (B, C) bool."""
    sym_idx = {s: j for j, s in enumerate(syms)}
    P, A, CALL = {}, {}, []
    ks_all = []
    for fn in names:
        d = json.load(open(os.path.join(HERE, fn)))
        results = d["results"]
        B, C = len(results), len(syms)
        ks = np.array([int(np.searchsorted(grid, pk.ts(r["bar_k_utc"])))
                       for r in results], dtype=np.int64)
        ks_all.append(ks)
        call = np.zeros((B, C), dtype=bool)
        pred = {(H, v): np.full((B, C), np.nan)
                for H in HORIZONS for v in VARIANTS}
        for bi, r in enumerate(results):
            for row in r["onestep"]:
                j = sym_idx[row["coin"]]
                call[bi, j] = bool(row.get("step1_call_C1C4", False))
                for H in HORIZONS:
                    for v in VARIANTS:
                        val = row.get(f"pred_{H}min_pp_{v}")
                        if val is not None:
                            pred[(H, v)][bi, j] = val
        actual = {}
        for H in HORIZONS:
            a = np.full((B, C), np.nan)
            c0, c1 = closes[ks], closes[ks + H]
            ok = np.isfinite(c0) & np.isfinite(c1) & (c0 != 0)
            a[ok] = (c1[ok] - c0[ok]) / c0[ok] * 100.0
            actual[H] = a
        for k in pred:
            P.setdefault(k, []).append(pred[k])
        for k in actual:
            A.setdefault(k, []).append(actual[k])
        CALL.append(call)
    P = {k: np.concatenate(v, axis=0) for k, v in P.items()}
    A = {k: np.concatenate(v, axis=0) for k, v in A.items()}
    return P, A, np.concatenate(CALL, axis=0)


def fit_slope(p, a):
    ok = np.isfinite(p) & np.isfinite(a)
    if ok.sum() < 100:
        return None
    return float(np.sum(p[ok] * a[ok]) / np.sum(p[ok] ** 2))


def main():
    grid, closes, vols, syms = pk.load_cache()
    data = {w: load_window(names, grid, closes, syms)
            for w, names in BATCH.items()}
    out = {"fix_1_c1c4_gate": {}, "fix_2_calibration": {},
           "note": "Gate: score chain sums only where step1_call_C1C4. "
           "Calibration: slope b fitted on FINAL, applied to FINAL2."}

    print("=== fix 1: C1+C4 gate on the chain sums ===")
    for w in ("FINAL", "FINAL2"):
        P, A, CALL = data[w]
        print(f"--- {w} (gated rows: {int(CALL.sum())} of {CALL.size}, "
              f"{100.0 * CALL.mean():.1f}%) ---")
        out["fix_1_c1c4_gate"][w] = {}
        for H in HORIZONS:
            for v in VARIANTS:
                p, a = P[(H, v)], A[H]
                gated = metrics(p[CALL], a[CALL])
                rest = metrics(p[~CALL], a[~CALL])
                out["fix_1_c1c4_gate"][w][f"{H}m_{v}"] = {
                    "gated": gated, "complement": rest}
                print(f"  {H}m {v:8s} GATED n={gated['n']:6d} dir "
                      f"{gated['direction_pct']:5.2f}% MAE {gated['mae_pp']:.4f} "
                      f"vs zero {gated['mae_zero_pp']:.4f} "
                      f"({gated['mae_vs_zero_pct']:+.1f}%) | complement "
                      f"n={rest['n']:6d} dir {rest['direction_pct']:5.2f}% "
                      f"MAE {rest['mae_pp']:.4f}")

    print("\n=== fix 2: per-horizon calibration shrink (fit FINAL -> FINAL2) ===")
    PF, AF, _ = data["FINAL"]
    P2, A2, _ = data["FINAL2"]
    for H in HORIZONS:
        for v in VARIANTS:
            b = fit_slope(PF[(H, v)], AF[H])
            if b is None:
                continue
            cal = metrics(b * P2[(H, v)], A2[H])
            raw = metrics(P2[(H, v)], A2[H])
            out["fix_2_calibration"][f"{H}m_{v}"] = {
                "b_fit_on_FINAL": round(b, 4), "FINAL2_calibrated": cal,
                "FINAL2_raw": raw}
            print(f"  {H}m {v:8s} b={b:6.3f} | FINAL2 calibrated MAE "
                  f"{cal['mae_pp']:.4f} vs zero {cal['mae_zero_pp']:.4f} "
                  f"({cal['mae_vs_zero_pct']:+.1f}%) dir {cal['direction_pct']:.2f}% "
                  f"| raw MAE {raw['mae_pp']:.4f} dir {raw['direction_pct']:.2f}%")
    fn = os.path.join(HERE, "test_fixes_chains_20261128.json")
    json.dump(out, open(fn, "w"), indent=1)
    print(f"\nwrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
