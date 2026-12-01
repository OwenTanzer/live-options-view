#!/usr/bin/env python3
"""Variant AG (24h backtest loop) — step-1 C1+C4 with a
liquid-only board return.

The step-1 C1+C4 filter is the only call rule passing both legs at
1-min. This tests whether a liquid-only board sharpens it: the
board return is recomputed from the 20 liquid coins only (the
C1+C4-kept set) instead of all 29, then the same gate is applied
(sign(OLS)==sign(boardR_liquid) AND presence>=0.9). Scored on
the stride-15 batch rows, FINAL/FINAL2, both legs, against the
plain all-coin board on the same rows.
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
        # liquid-only board: mean 1-min return of the 20 C1C4-kept coins
        # for the JUST-COMPLETED bar (k-1 -> k), matching the batch's
        # boardR_pp definition. NOTE: using the bar-k -> k+1 return here
        # would leak the target (it gave a spurious 81-83% direction).
        liquid = np.array([s in ("ADA", "AVAX", "BTC", "DOGE", "ENA", "ETH",
                                  "HBAR", "HYPE", "LINK", "LTC", "NEAR",
                                  "ONDO", "QNT", "SOL", "SUI", "TAO", "UNI",
                                  "XLM", "XRP", "ZEC") for s in syms])
        cprev = closes[ks - 1]
        okp = np.isfinite(cprev) & np.isfinite(c0) & (cprev != 0)
        ret_prev = np.full((B, C), np.nan)
        ret_prev[okp] = (c0[okp] - cprev[okp]) / cprev[okp] * 100.0
        with np.errstate(invalid="ignore"):
            board_liq = np.nanmean(np.where(liquid, ret_prev, np.nan), axis=1)
        board_liq = np.repeat(board_liq[:, None], C, axis=1)
        pooled.setdefault(name, []).append(
            {"pred": pred, "actual": actual, "board": board,
             "board_liq": board_liq})
    out = {"variant": "c1c4-liquid-board",
           "method": ("step-1 C1+C4 with the board return "
                      "recomputed from the 20 liquid coins only, gated by "
                      "sign(OLS)==sign(boardR_liquid) AND presence>=0.9, "
                      "scored on the same rows"),
           "presence_train": {syms[j]: round(float(presence[j]), 4)
                              for j in range(len(syms))},
           "tests": {}}
    for name, chunks in pooled.items():
        P = np.concatenate([c["pred"] for c in chunks], axis=0)
        A = np.concatenate([c["actual"] for c in chunks], axis=0)
        B = np.concatenate([c["board"] for c in chunks], axis=0)
        board_liq = np.concatenate([c["board_liq"] for c in chunks], axis=0)
        n_coins = P.shape[1]
        pres = np.tile(presence, (P.shape[0], 1))
        gate0 = (np.sign(P) == np.sign(B)) & (pres >= 0.9)
        m0 = bc.metrics(P[gate0].ravel(), A[gate0].ravel())
        print(f"{name} C1C4 (all-coin board): n={m0['n']} dir "
              f"{m0['direction_pct']}% MAE {m0['mae_pp']} vs zero "
              f"{m0['mae_zero_pp']} ({m0['mae_vs_zero_pct']:+.1f}%)")
        out["tests"][f"{name}_C1C4_all_board"] = m0
        gate = (np.sign(P) == np.sign(board_liq)) & (pres >= 0.9)
        m = bc.metrics(P[gate].ravel(), A[gate].ravel())
        print(f"{name} C1C4 (liquid board): n={m['n']} dir "
              f"{m['direction_pct']}% MAE {m['mae_pp']} vs zero "
              f"{m['mae_zero_pp']} ({m['mae_vs_zero_pct']:+.1f}%)")
        out["tests"][f"{name}_C1C4_liquid_board"] = m
    fn = os.path.join(HERE, "test_c1c4_liquid_board_20261128.json")
    json.dump(out, open(fn, "w"), indent=1)
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
