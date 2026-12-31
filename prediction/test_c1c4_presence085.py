#!/usr/bin/env python3
"""Variant Z (24h backtest loop) — step-1 C1+C4 with a
looser bar-presence threshold (0.85 instead of the verified 0.9).

The step-1 C1+C4 filter is the only call rule passing both legs at
1-min. This tests whether a looser presence gate (more coverage,
BCH back in) still passes: emit a call only when sign(OLS)==sign
(boardR) AND the coin's train bar-presence >= 0.85 (vs 0.9).
Scored on the stride-15 batch bars, FINAL/FINAL2, both legs, for
both thresholds on the same rows, so the comparison is apples-to-
apples.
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


def main():
    grid, closes, vols, syms = pk.load_cache()
    sym_idx = {s: j for j, s in enumerate(syms)}
    w = json.load(open(os.path.join(HERE, "weights.json")))
    presence = np.array([w["bar_presence_train"][s] for s in syms])
    pooled = {}
    for name, fn in BATCHES:
        d = json.load(open(os.path.join(HERE, fn)))
        ks = np.array([int(np.searchsorted(grid, pk.ts(r["bar_k_utc"])))
                       for r in d["results"]], dtype=np.int64)
        B, C = len(d["results"]), len(syms)
        pred = np.full((B, C), np.nan)
        board = np.full((B, C), np.nan)
        for bi, r in enumerate(d["results"]):
            for row in r["onestep"]:
                j = sym_idx[row["coin"]]
                if row.get("step1_pred_pp_OLS") is not None:
                    pred[bi, j] = row["step1_pred_pp_OLS"]
                board[bi, j] = row["boardR_pp"]
        c0 = closes[ks]
        c1 = closes[ks + 1]
        ok = np.isfinite(c0) & np.isfinite(c1) & (c0 != 0)
        actual = np.full((B, C), np.nan)
        actual[ok] = (c1[ok] - c0[ok]) / c0[ok] * 100.0
        pooled.setdefault(name, []).append(
            {"pred": pred, "actual": actual, "board": board})
    out = {"variant": "c1c4-presence-0.85",
           "method": ("step-1 C1+C4 with train bar-presence >= 0.85 "
                      "(vs the verified 0.9), scored on the same rows"),
           "presence_train": {syms[j]: round(float(presence[j]), 4)
                              for j in range(len(syms))},
           "tests": {}}
    for name, chunks in pooled.items():
        P = np.concatenate([c["pred"] for c in chunks], axis=0)
        A = np.concatenate([c["actual"] for c in chunks], axis=0)
        B = np.concatenate([c["board"] for c in chunks], axis=0)
        n_coins = P.shape[1]
        pres = np.tile(presence, (P.shape[0], 1))
        for thr in (0.9, 0.85):
            gate = (np.sign(P) == np.sign(B)) & (pres >= thr)
            m = bc.metrics(P[gate].ravel(), A[gate].ravel())
            print(f"{name} presence>={thr}: n={m['n']} dir "
                  f"{m['direction_pct']}% MAE {m['mae_pp']} vs zero "
                  f"{m['mae_zero_pp']} ({m['mae_vs_zero_pct']:+.1f}%)")
            out["tests"][f"{name}_presence_{thr}"] = m
    fn = os.path.join(HERE, "test_c1c4_presence085_20261128.json")
    json.dump(out, open(fn, "w"), indent=1)
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
