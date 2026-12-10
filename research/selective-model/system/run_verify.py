#!/usr/bin/env python3
"""Verification runner: replay the study's folds through the BUILT system
(selective_system.py) and compare against the study JSON.

Run attached in the foreground (no nohup — orphaned background children
get reaped). Feature computation peaks ~3.4GB, ~70s; folds ~35s.

  python3 run_verify.py [--folds A B FINAL FINAL2 SEPT]

Writes verify_2026-12-10.json next to this script. Exit code 0 only if
both headline targets reproduce within tolerance (0.1pp):
  F7 q90 pooled FINAL+FINAL2: 64.65% (n=12,266)
  fade45 pooled FINAL+FINAL2: 62.51% (n=707)
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import selective_system as ss  # noqa: E402

OUT = os.path.join(HERE, "verify_2026-12-10.json")
TOL_PP = 0.1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--folds", nargs="+", default=ss.FOLD_ORDER)
    args = ap.parse_args()
    t0 = time.time()
    study = json.load(open(ss.STUDY_JSON))["per_fold"]
    data = ss.load_study_data()
    f, g1, valid1, syms = data["f"], data["g1"], data["valid1"], data["syms"]
    fade = data["fade"]

    results = {"mode": "verification_built_system",
               "study": ss.STUDY_JSON,
               "tolerance_pp": TOL_PP,
               "folds": {}}
    f7_cells, f7_95_cells, fade_cells = [], [], []
    for fold in args.folds:
        ft0 = time.time()
        f7_90 = ss.F7System(q=0.90)
        r90 = ss.run_f7_fold(f7_90, f, g1, valid1, syms, fold)
        f7_95 = ss.F7System(q=0.95)
        r95 = ss.run_f7_fold(f7_95, f, g1, valid1, syms, fold)
        rf = ss.run_fade45_fold(fade, fold)
        s90, s95, sf = study[fold]["cells_1m"]["F7_q90"], study[fold]["cells_1m"]["F7_q95"], study[fold]["cells_fade"]["fade45_down"]

        def cmp_(built, ref, keys):
            return {k: {"built": built.get(k), "study": ref.get(k),
                        "delta": (round(built[k] - ref[k], 2)
                                  if isinstance(built.get(k), (int, float))
                                  and isinstance(ref.get(k), (int, float)) else None)}
                    for k in keys}

        entry = {
            "F7_q90": cmp_(r90["F7"], s90, ["direction_pct", "n", "coverage_pct"]),
            "F7_q90_extra": {"q_built": r90["q_val"], "q_study": study[fold]["q90"],
                             "sparse_built": r90["sparse_coins_dropped"],
                             "sparse_study": study[fold]["sparse_coins_dropped"],
                             "sparse_match": r90["sparse_coins_dropped"] == study[fold]["sparse_coins_dropped"],
                             "up_share": r90["up_share"],
                             "calls_per_day": r90["F7"]["calls_per_day"],
                             "cal_mae": r90["F7"].get("cal_mae")},
            "F7_q95": cmp_(r95["F7"], s95, ["direction_pct", "n", "coverage_pct"]),
            "C1C4_check": cmp_(r90["C1C4_OLS_check"], study[fold]["cells_1m"]["C1C4_OLS"],
                                ["direction_pct", "n"]),
            "fade45": cmp_(rf, sf, ["direction_pct", "n", "coverage_pct"]),
            "fade45_extra": {"m_built": rf["m_down_pp"],
                             "m_study": study[fold]["fade"]["45"]["m_down_pp"],
                             "calls_per_day": rf["calls_per_day"]},
        }
        results["folds"][fold] = entry
        if fold in ("FINAL", "FINAL2"):
            f7_cells.append(r90["F7"])
            f7_95_cells.append(r95["F7"])
            fade_cells.append(rf)
        print(f"fold {fold}: F7q90 {r90['F7']['direction_pct']}% (study "
              f"{s90['direction_pct']}%, n {r90['F7']['n']} vs {s90['n']}) | "
              f"F7q95 {r95['F7']['direction_pct']}% (study {s95['direction_pct']}%) | "
              f"fade45 {rf['direction_pct']}% (study {sf['direction_pct']}%, "
              f"n {rf['n']} vs {sf['n']}) | {time.time()-ft0:.0f}s", flush=True)

    pooled_f7 = ss.pooled_direction(f7_cells)
    pooled_f7_95 = ss.pooled_direction(f7_95_cells)
    pooled_fade = ss.pooled_direction(fade_cells)
    results["pooled_FINAL_FINAL2"] = {
        "F7_q90": {**pooled_f7, "study_pct": 64.65, "study_n": 12266,
                   "delta_pp": round(pooled_f7["direction_pct"] - 64.65, 2)},
        "F7_q95": {**pooled_f7_95, "study_pct": 65.83, "study_n": 5740,
                   "delta_pp": round(pooled_f7_95["direction_pct"] - 65.83, 2)},
        "fade45": {**pooled_fade, "study_pct": 62.51, "study_n": 707,
                   "delta_pp": round(pooled_fade["direction_pct"] - 62.51, 2)},
    }
    ok = (abs(results["pooled_FINAL_FINAL2"]["F7_q90"]["delta_pp"]) <= TOL_PP
          and abs(results["pooled_FINAL_FINAL2"]["fade45"]["delta_pp"]) <= TOL_PP
          and results["pooled_FINAL_FINAL2"]["F7_q90"]["n"] == 12266
          and results["pooled_FINAL_FINAL2"]["fade45"]["n"] == 707)
    results["verdict"] = "PASS" if ok else "FAIL"
    results["elapsed_s"] = round(time.time() - t0, 1)
    json.dump(results, open(OUT, "w"), indent=1)
    print(f"\npooled FINAL+FINAL2: F7q90 {pooled_f7['direction_pct']}% "
          f"(study 64.65%, n {pooled_f7['n']} vs 12266) | F7q95 "
          f"{pooled_f7_95['direction_pct']}% (study 65.83%) | fade45 "
          f"{pooled_fade['direction_pct']}% (study 62.51%, n {pooled_fade['n']} vs 707)")
    print(f"verdict: {results['verdict']} — wrote {OUT}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
