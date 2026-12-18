#!/usr/bin/env python3
"""Variant AI (24h backtest loop) — September confirmation of
the step-1 C1+C4 filter with the 0.95 presence threshold.

The C1+C4 filter is the only call rule passing both legs at 1-min,
validated on FINAL (Nov 1-11) and FINAL2 (Nov 11-28). This tests
whether the stricter 0.95 presence threshold (variant R) also holds
on a third, earlier window — September 2026 — using the fresh
September batch (stride 15, frozen weights). Scores the C1+C4 calls
with presence>=0.95 and with presence>=0.9 on September, both legs.
"""
import json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backtest_chains as bc
import pklib as pk

HERE = os.path.dirname(os.path.abspath(__file__))
BATCH = "loop_24h/sept_batch/batch_20260901-0000_20260930-2300_60step.json"


def main():
    grid, closes, vols, syms = pk.load_cache()
    sym_idx = {s: j for j, s in enumerate(syms)}
    d = json.load(open(os.path.join(HERE, BATCH)))
    ks = np.array([int(np.searchsorted(grid, pk.ts(r["bar_k_utc"])))
                   for r in d["results"]], dtype=np.int64)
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
    m_all = bc.metrics(pred.ravel(), actual.ravel())
    m_c1 = bc.metrics(pred[call].ravel(), actual[call].ravel())
    print(f"SEPTEMBER: all step-1 n={m_all['n']} dir {m_all['direction_pct']}% "
          f"MAE {m_all['mae_pp']} vs zero {m_all['mae_zero_pp']} | "
          f"C1C4 (0.9) n={m_c1['n']} dir {m_c1['direction_pct']}% "
          f"MAE {m_c1['mae_pp']} vs zero {m_c1['mae_zero_pp']}")
    w = json.load(open(os.path.join(HERE, "weights.json")))
    presence = np.array([w["bar_presence_train"][s] for s in syms])
    pres = np.tile(presence, (pred.shape[0], 1))
    gate95 = call & (pres >= 0.95)
    m95 = bc.metrics(pred[gate95].ravel(), actual[gate95].ravel())
    print(f"SEPTEMBER: C1C4 (0.95) n={m95['n']} dir {m95['direction_pct']}% "
          f"MAE {m95['mae_pp']} vs zero {m95['mae_zero_pp']}")
    out = {"variant": "c1c4-september-presence-0.95",
           "method": ("step-1 C1+C4 filter with presence>=0.95 "
                      "(vs 0.9) scored on September 2026 (a third window, "
                      "earlier than the Oct-Nov train and the Nov test "
                      "windows), stride-15 batch, frozen weights"),
           "tests": {"SEPTEMBER_all_step1": m_all,
                     "SEPTEMBER_C1C4_0.9": m_c1,
                     "SEPTEMBER_C1C4_0.95": m95}}
    fn = os.path.join(HERE, "test_c1c4_september_095_20261128.json")
    json.dump(out, open(fn, "w"), indent=1)
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
