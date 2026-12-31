#!/usr/bin/env python3
"""Variant A (24h backtest loop, cycle 1) — derived-5m calibration.

Round 7 found the one replicating lead: the derived (chain-sum) 5m
direction beats the direct 5m model on all six folds, but its MAE
fails vs zero on all six — a lead needing a SIZE fix, not a gain.
This tests the size fix: fit a calibration slope b (through-origin
regression of actual on prediction) on FINAL, apply the calibrated
prediction (b * pred) to FINAL2, and score both legs (direction vs
50%, MAE vs predicting no change). The slope is fitted on FINAL and
tested on FINAL2, so the calibration itself is out-of-sample on the
test window (the chain weights underneath overlap FINAL — noted).

Reuses backtest_chains.score_chunk for the per-row predictions and
actuals, so the numbers match the chain backtest exactly.
"""
import json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backtest_chains as bc
import pklib as pk

HERE = os.path.dirname(os.path.abspath(__file__))
BATCHES = [
    ("FINAL", "backtest_chains/batch_20261101-0000_20261110-2200_60step.json"),
    ("FINAL2", "backtest_chains/batch_20261111-0000_20261119-2200_60step.json"),
    ("FINAL2", "backtest_chains/batch_20261120-0000_20261128-2100_60step.json"),
]


def fit_slope(p, a):
    ok = np.isfinite(p) & np.isfinite(a)
    p, a = p[ok], a[ok]
    denom = float(np.sum(p * p))
    if denom <= 0 or len(p) < 100:
        return None
    return float(np.sum(p * a) / denom)


def main():
    grid, closes, vols, syms = pk.load_cache()
    pooled = {}
    for name, fn in BATCHES:
        d = json.load(open(os.path.join(HERE, fn)))
        sc = bc.score_chunk(d, grid, closes, syms)
        pooled.setdefault(name, []).append(sc)
    out = {"variant": "derived-5m-calibration",
           "method": ("calibration slope b (through-origin) fitted on FINAL, "
                      "applied to FINAL2; chain weights overlap FINAL, the "
                      "slope itself is out-of-sample on FINAL2"),
           "horizons": {}}
    for H in (5,):
        for v in ("SIGNOLS", "OLS"):
            P = {n: np.concatenate([s["pred"][(H, v)] for s in scs], axis=0)
                 for n, scs in pooled.items()}
            A = {n: np.concatenate([s["actual"][H] for s in scs], axis=0)
                 for n, scs in pooled.items()}
            b = fit_slope(P["FINAL"].ravel(), A["FINAL"].ravel())
            raw = bc.metrics(P["FINAL2"].ravel(), A["FINAL2"].ravel())
            cal = bc.metrics((b * P["FINAL2"]).ravel(), A["FINAL2"].ravel()) \
                if b is not None else None
            print(f"H={H}m {v}: slope b={b} | FINAL2 raw dir "
                  f"{raw['direction_pct']}% MAE {raw['mae_pp']} vs zero "
                  f"{raw['mae_zero_pp']} | calibrated dir "
                  f"{cal['direction_pct'] if cal else None}% MAE "
                  f"{cal['mae_pp'] if cal else None} vs zero "
                  f"{cal['mae_zero_pp'] if cal else None}")
            out["horizons"][f"{H}m_{v}"] = {
                "slope_b_fit_on_FINAL": b,
                "FINAL2_raw": raw, "FINAL2_calibrated": cal,
                "FINAL_n": int(np.isfinite(P["FINAL"]).sum()),
                "FINAL2_n": int(np.isfinite(P["FINAL2"]).sum())}
    fn = os.path.join(HERE, "test_derived5m_calib_20261128.json")
    json.dump(out, open(fn, "w"), indent=1)
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
