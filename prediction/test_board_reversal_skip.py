#!/usr/bin/env python3
"""Variant D (24h backtest loop) — board-reversal skip on step-1 calls.

Board reversal is the miss mechanism (on wrong step-1 calls the board's
next-bar return flips sign ~59-74% of the time). This tests whether
SKIPPING step-1 calls right after the board reversed lifts accuracy:
at bar k, skip the call when sign(boardR[k]) != sign(boardR[k-1]),
where boardR is the 1-min board return (cross-coin mean). Both board
returns are known at bar k (past-only). Tested on the stride-15 batch
bars (the ones with step-1 predictions), FINAL/FINAL2, both legs,
for (a) all step-1 rows and (b) the C1+C4-gated calls only.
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
    # 1-min board return per grid bar (cross-coin mean, NaN-aware)
    rets1 = np.full_like(closes, np.nan)
    rets1[1:] = (closes[1:] - closes[:-1]) / closes[:-1] * 100.0
    with np.errstate(invalid="ignore"):
        board1 = np.nanmean(np.where(np.isfinite(rets1), rets1, np.nan), axis=1)
    pooled = {}
    for name, fn in BATCHES:
        d = json.load(open(os.path.join(HERE, fn)))
        ks = np.array([int(np.searchsorted(grid, pk.ts(r["bar_k_utc"])))
                       for r in d["results"]], dtype=np.int64)
        # per (bar, coin): OLS step-1 pred, C1+C4 flag, actual 1-min return
        B, C = len(d["results"]), len(syms)
        pred = np.full((B, C), np.nan)
        call = np.zeros((B, C), dtype=bool)
        for bi, r in enumerate(d["results"]):
            for row in r["onestep"]:
                j = sym_idx[row["coin"]]
                if row.get("step1_pred_pp_OLS") is not None:
                    pred[bi, j] = row["step1_pred_pp_OLS"]
                call[bi, j] = bool(row.get("step1_call_C1C4"))
        c0 = closes[ks]
        c1 = closes[ks + 1]
        ok = np.isfinite(c0) & np.isfinite(c1) & (c0 != 0)
        actual = np.full((B, C), np.nan)
        actual[ok] = (c1[ok] - c0[ok]) / c0[ok] * 100.0
        # board reversal at bar k: sign(board[ks]) != sign(board[ks-1])
        b_now = board1[ks]
        b_prev = board1[ks - 1]
        reversed_ = (np.sign(b_now) != np.sign(b_prev)) & np.isfinite(b_now) \
            & np.isfinite(b_prev)
        rev = np.repeat(reversed_[:, None], C, axis=1)
        pooled.setdefault(name, []).append(
            {"pred": pred, "actual": actual, "call": call, "rev": rev})
    out = {"variant": "board-reversal-skip",
           "method": ("skip a step-1 call when the 1-min board reversed at "
                      "bar k (sign(boardR[k]) != sign(boardR[k-1])); both "
                      "board returns known at bar k, past-only"),
           "tests": {}}
    for name, chunks in pooled.items():
        P = np.concatenate([c["pred"] for c in chunks], axis=0)
        A = np.concatenate([c["actual"] for c in chunks], axis=0)
        CALL = np.concatenate([c["call"] for c in chunks], axis=0)
        REV = np.concatenate([c["rev"] for c in chunks], axis=0)
        m_all = bc.metrics(P.ravel(), A.ravel())
        m_norev = bc.metrics(P[~REV].ravel(), A[~REV].ravel())
        m_c1 = bc.metrics(P[CALL].ravel(), A[CALL].ravel())
        m_c1_norev = bc.metrics(P[CALL & ~REV].ravel(), A[CALL & ~REV].ravel())
        print(f"{name}: all n={m_all['n']} dir {m_all['direction_pct']}% | "
              f"no-reversal n={m_norev['n']} dir {m_norev['direction_pct']}% | "
              f"C1C4 n={m_c1['n']} dir {m_c1['direction_pct']}% | "
              f"C1C4+no-rev n={m_c1_norev['n']} dir {m_c1_norev['direction_pct']}%")
        out["tests"][name] = {"all_step1": m_all, "no_reversal": m_norev,
                              "C1C4": m_c1, "C1C4_no_reversal": m_c1_norev,
                              "reversal_share_pct": round(
                                  float(REV[np.isfinite(P)].mean() * 100.0), 2)}
    fn = os.path.join(HERE, "test_board_reversal_skip_20261128.json")
    json.dump(out, open(fn, "w"), indent=1)
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
