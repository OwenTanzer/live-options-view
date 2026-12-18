#!/usr/bin/env python3
"""Variant T (24h backtest loop) — step-1 C1+C4 with a
minimum board-move threshold.

The step-1 C1+C4 filter is the only call rule passing both legs at
1-min. This tests whether requiring a clearly-moving board lifts it:
emit a call only when sign(OLS)==sign(boardR) AND the coin's train
bar-presence >= 0.9 AND |boardR| >= 0.05pp (a meaningful board move,
not just sign agreement). Scored on the stride-15 batch bars,
FINAL/FINAL2, both legs, against the plain C1+C4 on the same rows.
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
    out = {"variant": "c1c4-board-move-0.05",
           "method": ("step-1 C1+C4 with |boardR| >= 0.05pp "
                      "(a clearly-moving board) added to the verified "
                      "sign-agreement + presence>=0.9 gate, scored on the "
                      "same rows"),
           "presence_train": {syms[j]: round(float(presence[j]), 4)
                              for j in range(len(syms))},
           "tests": {}}
    for name, chunks in pooled.items():
        P = np.concatenate([c["pred"] for c in chunks], axis=0)
        A = np.concatenate([c["actual"] for c in chunks], axis=0)
        B = np.concatenate([c["board"] for c in chunks], axis=0)
        n_coins = P.shape[1]
        pres = np.tile(presence, (P.shape[0], 1))
        gate0 = (np.sign(P) == np.sign(B)) & (pres >= 0.9)
        m0 = bc.metrics(P[gate0].ravel(), A[gate0].ravel())
        print(f"{name} C1C4 (0.9): n={m0['n']} dir {m0['direction_pct']}% "
              f"MAE {m0['mae_pp']} vs zero {m0['mae_zero_pp']} "
              f"({m0['mae_vs_zero_pct']:+.1f}%)")
        out["tests"][f"{name}_C1C4_0.9"] = m0
        for bthr in (0.05, 0.10):
            gate = gate0 & (np.abs(B) >= bthr)
            m = bc.metrics(P[gate].ravel(), A[gate].ravel())
            print(f"{name} C1C4 + |boardR|>={bthr}: n={m['n']} dir "
                  f"{m['direction_pct']}% MAE {m['mae_pp']} vs zero "
                  f"{m['mae_zero_pp']} ({m['mae_vs_zero_pct']:+.1f}%)")
            out["tests"][f"{name}_C1C4_board_{bthr}"] = m
    fn = os.path.join(HERE, "test_c1c4_board_move_20261128.json")
    json.dump(out, open(fn, "w"), indent=1)
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
