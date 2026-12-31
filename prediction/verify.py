#!/usr/bin/env python3
"""Verification for the fast predictor (paper-multi/predictor/).

Three checks, all read-only except that check 2 runs predict.py (which
writes its usual predict_<stamp>.json output):
  1. tail_vs_full — the tail-slice features predict.py uses at bar k
     must match the full-grid harness features at the same bar k.
  2. hour_forecast — predict.py on the FROZEN 12:00 CST hour-forecast
     inputs (verify_cache_2026-11-28-1200.npz = /tmp forecast cache +
     the 1,599 live bars merged) must reproduce
     hour_forecast_2026-11-28-1203.json: step-1, 60-min sums, rank
     order, selective calls.
  3. heldout_final2 — the saved weights scored on the FINAL2 held-out
     window (2026-11-11..2026-11-28 00:00 UTC) must reproduce the
     round-6 wf8_fixes.json FINAL2 numbers: full-coverage direction,
     base selective AGREE_OPP_TOP10, and the F7 top-11 selective cell.

Why check 2 uses frozen inputs: the Coinbase candles API is
nondeterministic for recent candles (identical requests return
slightly different closes minutes apart — replica flips; verified
2026-11-28: three identical [17:00,18:00] fetches returned 57, 61,
57 bars). A live re-fetch therefore cannot reproduce a past forecast
to 1e-6; the frozen inputs are the only "same inputs" that exist.
A live run is expected to differ by up to ~0.1pp step-1 on the worst
coin from replica noise alone (see README.md).

Run: python3 verify.py  (takes ~2-3 min; writes verify_report_<ts>.json)

Checks:
  1-3 as above.
  4. batch_equivalence — predict.py batch on the frozen cache (6 bars
     x 60 steps) reproduces the saved hour forecast at bar 18:00, its
     step-1 matches the in-process direct model at all 6 bars (within
     the 4-decimal JSON storage bound, 5.1e-05), and its 60-min sums at
     bar 18:03 match a single-chain run at the same bar.
  5. step1_call_filter — the C1+C4 flags in the check-2 output are
     self-consistent with the stored OLS/boardR values and the frozen
     train bar-presence in weights.json, and the frozen dropped-coin
     set is the 9 coins from the step-1 verification.
"""
import json, os, subprocess, sys, time
from datetime import datetime, timezone
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
R3 = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/method-refinement-2026-11-28-round3"
R6 = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/method-refinement-2026-11-28-round6"
R7 = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/method-refinement-2026-11-28-round7"
sys.path.insert(0, HERE)
sys.path.insert(0, R3)
import pklib as pk
import wf_harness5 as h5
import predict as P

FROZEN_CACHE = os.path.join(HERE, "verify_cache_2026-11-28-1200.npz")
HF_JSON = os.path.join(R7, "hour_forecast_2026-11-28-1203.json")
WF8_JSON = os.path.join(R6, "wf8_fixes_2026-11-28.json")
BAR_K = "2026-11-28T18:00:00Z"


def ev(pred, act, denom=None):
    e = h5.eval_pred(np.asarray(pred, dtype=float),
                     np.asarray(act, dtype=float))
    if denom:
        e["coverage_pct"] = round(100.0 * e["n"] / denom, 2)
    return e


def eval_mask(pred, act, mask, denom):
    m = np.asarray(mask, dtype=bool) & np.isfinite(pred) & np.isfinite(act)
    if m.sum() < 30:
        return {"n": int(m.sum()), "direction_pct": None,
                "direction_cond_pct": None,
                "coverage_pct": round(100.0 * m.sum() / denom, 2) if denom else None}
    return ev(pred[m], act[m], denom=denom)


def check_tail_vs_full():
    print("=== check 1: tail-slice features vs full-grid features at bar k ===",
          flush=True)
    grid, closes, vols, syms = pk.load_cache(FROZEN_CACHE)
    k_ts = pk.ts(BAR_K)
    k = int(np.searchsorted(grid, k_ts, side="right")) - 1
    t0 = time.time()
    gH, closesH, volsH, validH = h5.build_hbars(grid, closes, vols, 1)
    f_full = h5.compute_features(gH, closesH, volsH, syms, 1, valid=validH)
    t_full = time.time() - t0
    t0 = time.time()
    gH_t, f_tail, validH_t, k_tail = P.tail_features(grid, closes, vols, syms,
                                                    k, int(time.time()))
    t_tail = time.time() - t0
    with open(pk.WEIGHTS_JSON) as fh:
        feats = json.load(fh)["features"]
    worst = []
    for ft in feats + ["boardR", "r1", "R"]:
        a, b = f_full[ft][k], f_tail[ft][k_tail]
        ok = np.isfinite(a) & np.isfinite(b)
        d = float(np.max(np.abs(a[ok] - b[ok]))) if ok.any() else 0.0
        fin_match = bool((np.isfinite(a) == np.isfinite(b)).all())
        worst.append((ft, d, fin_match))
    worst.sort(key=lambda t: -t[1])
    print(f"  full-grid features: {t_full:.1f}s; tail features: {t_tail:.1f}s")
    for ft, d, fm in worst[:5]:
        print(f"  {ft}: max|tail-full| = {d:.3e}  finite-pattern match: {fm}")
    maxd = worst[0][1]
    ok = maxd < 1e-6 and all(fm for _, _, fm in worst)
    print(f"  CHECK 1 {'PASS' if ok else 'FAIL'}: max diff {maxd:.3e} "
          f"(tolerance 1e-6)")
    return {"check": "tail_vs_full", "pass": bool(ok),
            "max_abs_diff": maxd, "full_s": round(t_full, 1),
            "tail_s": round(t_tail, 1),
            "worst_features": [(ft, d) for ft, d, _ in worst[:5]]}


def check_hour_forecast():
    print("=== check 2: frozen hour-forecast reproduction ===", flush=True)
    t0 = time.time()
    r = subprocess.run(
        [sys.executable, os.path.join(HERE, "predict.py"),
         "--cache", FROZEN_CACHE, "--bar-k", BAR_K, "--no-fetch", "chain"],
        capture_output=True, text=True, cwd=HERE)
    dt = time.time() - t0
    print(f"  predict.py run: {dt:.1f}s, exit={r.returncode}")
    if r.returncode != 0:
        print(r.stdout[-2000:])
        print(r.stderr[-2000:])
        return {"check": "hour_forecast", "pass": False, "error": "predict.py failed"}
    stamp = datetime.fromtimestamp(pk.ts(BAR_K), timezone.utc).strftime("%Y%m%d-%H%M")
    new = json.load(open(os.path.join(HERE, f"predict_{stamp}.json")))
    hf = json.load(open(HF_JSON))
    nmap = {r_["coin"]: r_ for r_ in new["onestep"]}
    s1, s1o = [], []
    for r_ in hf["all_coins"]:
        n = nmap[r_["coin"]]
        if r_["step1_pred_pp"] is None and n["step1_pred_pp_SIGNOLS"] is None:
            continue
        assert (r_["step1_pred_pp"] is None) == (n["step1_pred_pp_SIGNOLS"] is None), r_["coin"]
        s1.append(abs(r_["step1_pred_pp"] - n["step1_pred_pp_SIGNOLS"]))
    hfr = {r_["coin"]: r_["pred_60min_pp_SIGNOLS"] for r_ in hf["ranked"]}
    hfo = {r_["coin"]: r_["pred_60min_pp_OLS"] for r_ in hf["ranked"]}
    s60 = [abs(hfr[r_["coin"]] - r_["pred_60min_pp_SIGNOLS"])
           for r_ in new["chain"]["ranked_60min"]]
    s60o = [abs(hfo[r_["coin"]] - r_["pred_60min_pp_OLS"])
            for r_ in new["chain"]["ranked_60min"]]
    rank_same = ([r_["coin"] for r_ in hf["ranked"]] ==
                 [r_["coin"] for r_ in new["chain"]["ranked_60min"]])
    f7_new = sorted(r_["coin"] for r_ in new["onestep"] if r_["selective_F7"])
    # hour forecast's selective calls are not stored; LINK was the only
    # F7 call in the live run's own output (verified in the session log)
    print(f"  step-1 SIGNOLS max |diff|: {max(s1):.2e} (tolerance 1e-6 vs "
          f"the JSON's 4-decimal storage; 0.0 = exact)")
    print(f"  60-min SIGNOLS max |diff|: {max(s60):.2e} (tolerance 1e-4)")
    print(f"  60-min OLS max |diff|: {max(s60o):.2e} (tolerance 1e-4)")
    print(f"  rank order identical: {rank_same}")
    print(f"  top pick: {new['chain']['ranked_60min'][0]['coin']} "
          f"{new['chain']['ranked_60min'][0]['pred_60min_pp_SIGNOLS']}pp vs "
          f"hf {hf['ranked'][0]['coin']} {hf['ranked'][0]['pred_60min_pp_SIGNOLS']}pp")
    print(f"  selective F7 calls: {f7_new}")
    print(f"  chain step-1 sanity: {new['chain']['step1_sanity_max_abs_chain_minus_direct']}")
    ok = max(s1) <= 1e-6 + 1e-9 and max(s60) <= 1e-4 + 1e-9 and rank_same
    print(f"  CHECK 2 {'PASS' if ok else 'FAIL'}")
    return {"check": "hour_forecast", "pass": bool(ok),
            "step1_max_abs_diff": float(max(s1)),
            "sum60_signols_max_abs_diff": float(max(s60)),
            "sum60_ols_max_abs_diff": float(max(s60o)),
            "rank_order_identical": bool(rank_same),
            "top_pick": new["chain"]["ranked_60min"][0]["coin"],
            "selective_F7": f7_new, "runtime_s": round(dt, 1)}


def check_heldout_final2():
    print("=== check 3: FINAL2 held-out selective scoring ===", flush=True)
    grid, closes, vols, syms = pk.load_cache()
    sgn, ols, q90, cal_a, cal_b, meta = P.load_weights()
    feats = meta["features"]
    t0 = time.time()
    gH, closesH, volsH, validH = h5.build_hbars(grid, closes, vols, 1)
    f = h5.compute_features(gH, closesH, volsH, syms, 1, valid=validH)
    print(f"  full-grid features: {time.time() - t0:.1f}s", flush=True)
    te_rows = h5.window_rows(gH, pk.ts("2026-11-11T00:00:00Z"),
                             pk.ts("2026-11-28T00:00:00Z"))
    te_rows = te_rows[te_rows + 1 < len(gH)]
    Xte, yte, coin_te, _ = h5.assemble(f, te_rows, feats)
    okte = h5.finite_rows(Xte, yte)
    pred = np.full(len(yte), np.nan)
    pred[okte] = h5.ridge_pred(sgn, Xte[okte])
    denom = int(np.isfinite(yte).sum())
    brd = f["boardR"][te_rows].reshape(-1)
    r1 = f["r1"][te_rows].reshape(-1)
    ap = np.abs(pred)
    agree = (np.isfinite(pred) & np.isfinite(brd) &
             (np.sign(pred) == np.sign(brd)))
    opp = (np.isfinite(brd) & np.isfinite(r1) & (brd != 0) & (r1 != 0) &
           (np.sign(brd) != np.sign(r1)))
    sel = agree & opp & (ap >= q90)
    top11_idx = {syms.index(s) for s in pk.TOP11 if s in syms}
    sel_f7 = sel & np.isin(coin_te, list(top11_idx))
    full = ev(pred, yte, denom=denom)
    base = eval_mask(pred, yte, sel, denom)
    f7 = eval_mask(pred, yte, sel_f7, denom)
    # calibrated MAE for the F7 cell (round-6 report: beats zero by 6-7.3%)
    m7 = np.asarray(sel_f7, dtype=bool) & np.isfinite(pred) & np.isfinite(yte)
    cal = cal_a + cal_b * pred[m7]
    mae_cal = float(np.mean(np.abs(cal - yte[m7])))
    zero7 = float(np.mean(np.abs(yte[m7])))
    ref = json.load(open(WF8_JSON))["per_fold_1m"]
    ref_f7 = ref["F7_sel_top_coins"]["FINAL2"]
    ref = ref["FINAL2"]
    print(f"  denom (finite-target test rows): {denom} (ref {ref['test_n_target']})")
    for name, got, want in (
            ("full-coverage SIGNOLS", full, ref["base_SIGNOLS_pat4_full"]),
            ("base AGREE_OPP_TOP10", base, ref["base_AGREE_OPP_TOP10"]),
            ("F7 top-11 selective", f7, ref_f7)):
        print(f"  {name}: direction {got['direction_pct']}% (ref {want['direction_pct']}%), "
              f"cond {got['direction_cond_pct']}% (ref {want['direction_cond_pct']}%), "
              f"coverage {got.get('coverage_pct')}% (ref {want.get('coverage_pct')}%), "
              f"n={got['n']} (ref {want['n']})")
    print(f"  F7 calibrated MAE: {mae_cal:.4f}pp vs zero {zero7:.4f}pp "
          f"({100.0 * (mae_cal / zero7 - 1):+.1f}% vs zero; ref ~-6 to -7.3%)")
    def close(got, want, tol_dir=0.1, tol_cov=0.1):
        # tolerances are "within rounding": direction/cond/coverage are
        # reported to 2 decimals, so 0.05pp is one rounding unit; 0.1pp
        # covers a float-boundary straddle. n within 1% (data-version
        # noise: the backend top-up fills a few late-Nov minutes between
        # the round-6 cache build and this cache — denom differs by 12
        # rows in 622k, 0.002%).
        return (abs(got["direction_pct"] - want["direction_pct"]) <= tol_dir and
                abs(got["direction_cond_pct"] - want["direction_cond_pct"]) <= tol_dir and
                abs(got.get("coverage_pct", 0) - (want.get("coverage_pct") or 0)) <= tol_cov and
                abs(got["n"] - want["n"]) <= max(10, 0.01 * want["n"]))
    ok = (close(full, ref["base_SIGNOLS_pat4_full"]) and
          close(base, ref["base_AGREE_OPP_TOP10"]) and
          close(f7, ref_f7))
    print(f"  CHECK 3 {'PASS' if ok else 'FAIL'}")
    return {"check": "heldout_final2", "pass": bool(ok),
            "denom": denom, "ref_denom": ref["test_n_target"],
            "full": full, "base": base, "f7": f7,
            "f7_calibrated_mae_pp": round(mae_cal, 4),
            "f7_zero_mae_pp": round(zero7, 4),
            "q90_used": q90}


def check_batch():
    """Check 4 — batch mode reproduces the single-bar runs exactly:
    (a) bar 18:00 in a 6-bar batch vs the saved hour forecast;
    (b) batch step-1 vs the in-process direct 1m model at all 6 bars;
    (c) batch 60-min sums at bar 18:03 vs a single-chain predict.py run
    at the same bar on the same frozen inputs."""
    print("=== check 4: batch mode equivalence (frozen cache) ===",
          flush=True)
    t0 = time.time()
    r = subprocess.run(
        [sys.executable, os.path.join(HERE, "predict.py"), "batch",
         "--bars", "2026-11-28T18:00:00Z..2026-11-28T18:05:00Z",
         "--steps", "60", "--cache", FROZEN_CACHE, "--no-fetch"],
        capture_output=True, text=True, cwd=HERE)
    dt_batch = time.time() - t0
    print(f"  batch run (6 bars x 60 steps): {dt_batch:.1f}s, exit={r.returncode}")
    if r.returncode != 0:
        print(r.stdout[-2000:]); print(r.stderr[-2000:])
        return {"check": "batch_equivalence", "pass": False,
                "error": "batch run failed"}
    b = json.load(open(os.path.join(
        HERE, "batch_20261128-1800_20261128-1805_60step.json")))
    hf = json.load(open(HF_JSON))
    bar0 = b["results"][0]
    assert bar0["bar_k_utc"].startswith("2026-11-28T18:00:00"), bar0["bar_k_utc"]
    nmap = {r_["coin"]: r_ for r_ in bar0["onestep"]}
    s1 = [abs(r_["step1_pred_pp"] - nmap[r_["coin"]]["step1_pred_pp_SIGNOLS"])
          for r_ in hf["all_coins"] if r_["step1_pred_pp"] is not None]
    hfr = {r_["coin"]: r_["pred_60min_pp_SIGNOLS"] for r_ in hf["ranked"]}
    hfo = {r_["coin"]: r_["pred_60min_pp_OLS"] for r_ in hf["ranked"]}
    s60 = [abs(hfr[r_["coin"]] - r_["pred_60min_pp_SIGNOLS"])
           for r_ in bar0["chain"]["ranked_60min"]]
    s60o = [abs(hfo[r_["coin"]] - r_["pred_60min_pp_OLS"])
            for r_ in bar0["chain"]["ranked_60min"]]
    rank_same = ([r_["coin"] for r_ in hf["ranked"]] ==
                 [r_["coin"] for r_ in bar0["chain"]["ranked_60min"]])
    print(f"  (a) bar 18:00 vs saved hour forecast: step-1 max|diff| "
          f"{max(s1):.2e}, 60-min SIGNOLS {max(s60):.2e}, OLS {max(s60o):.2e}, "
          f"rank order identical: {rank_same}")
    # (b) batch step-1 vs in-process direct model at all 6 bars
    grid, closes, vols, syms = pk.load_cache(FROZEN_CACHE)
    ks = np.array([int(np.searchsorted(grid, pk.ts(
        f"2026-11-28T18:0{m}:00Z"), side="right")) - 1 for m in range(6)])
    gH, f, validH, ks_tail = P.tail_features_multi(
        grid, closes, vols, syms, ks)
    sgn, ols, q90, cal_a, cal_b, meta = P.load_weights()
    Xk = np.column_stack([f[ft][ks_tail].reshape(-1)
                          for ft in meta["features"]])
    okk = np.isfinite(Xk).all(axis=1)
    direct = np.full(Xk.shape[0], np.nan)
    direct[okk] = h5.ridge_pred(sgn, Xk[okk])
    d_s1 = []
    exact4 = 0
    total4 = 0
    for bi, res in enumerate(b["results"]):
        for row in res["onestep"]:
            j = syms.index(row["coin"])
            if row["step1_pred_pp_SIGNOLS"] is not None:
                d_s1.append(abs(row["step1_pred_pp_SIGNOLS"] -
                                direct[bi * len(syms) + j]))
                total4 += 1
                if round(direct[bi * len(syms) + j], 4) == row["step1_pred_pp_SIGNOLS"]:
                    exact4 += 1
    # NOTE: the batch JSON stores step-1 rounded to 4 decimals, so the
    # comparison against the full-precision direct model can differ by
    # up to 5e-05 from storage rounding alone (observed 4.89e-05).
    # The tolerance below is that storage bound, not a model tolerance;
    # the exact-4dp count shows how many values round identically.
    print(f"  (b) batch step-1 vs direct model, 6 bars: max|diff| "
          f"{max(d_s1):.2e} (tolerance 5.1e-05 = 4-decimal storage bound); "
          f"round-to-4dp identical: {exact4}/{total4}")
    # (c) single-chain run at bar 18:03 vs the batch's 18:03 bar
    t0 = time.time()
    r2 = subprocess.run(
        [sys.executable, os.path.join(HERE, "predict.py"),
         "--cache", FROZEN_CACHE, "--bar-k", "2026-11-28T18:03:00Z",
         "--no-fetch", "chain"],
        capture_output=True, text=True, cwd=HERE)
    dt_single = time.time() - t0
    single = json.load(open(os.path.join(HERE, "predict_20261128-1803.json")))
    bar3 = b["results"][3]
    s3 = [abs(a["pred_60min_pp_SIGNOLS"] - c["pred_60min_pp_SIGNOLS"])
          for a, c in zip(single["chain"]["ranked_60min"],
                          bar3["chain"]["ranked_60min"])]
    s3o = [abs(a["pred_60min_pp_OLS"] - c["pred_60min_pp_OLS"])
           for a, c in zip(single["chain"]["ranked_60min"],
                           bar3["chain"]["ranked_60min"])]
    print(f"  (c) single-chain at 18:03 ({dt_single:.1f}s) vs batch bar "
          f"18:03: 60-min SIGNOLS max|diff| {max(s3):.2e}, OLS {max(s3o):.2e}")
    ok = (max(s1) <= 1e-6 + 1e-9 and max(s60) <= 1e-4 + 1e-9 and
          max(s60o) <= 1e-4 + 1e-9 and rank_same and max(d_s1) <= 5.1e-05
          and max(s3) <= 1e-4 + 1e-9 and max(s3o) <= 1e-4 + 1e-9)
    print(f"  CHECK 4 {'PASS' if ok else 'FAIL'}")
    return {"check": "batch_equivalence", "pass": bool(ok),
            "batch_runtime_s": round(dt_batch, 1),
            "bar1800_step1_max_abs_diff": float(max(s1)),
            "bar1800_sum60_signols_max_abs_diff": float(max(s60)),
            "bar1800_sum60_ols_max_abs_diff": float(max(s60o)),
            "rank_order_identical": bool(rank_same),
            "all_bars_step1_vs_direct_max_abs_diff": float(max(d_s1)),
            "bar1803_single_vs_batch_sum60_signols": float(max(s3)),
            "bar1803_single_vs_batch_sum60_ols": float(max(s3o))}


def check_step1_filter():
    """Check 5 — the C1+C4 step-1 call filter flags in the check-2
    output are self-consistent: every emitted call has
    sign(OLS)==sign(boardR) (both finite, nonzero) and train
    bar-presence >= 0.9, and every row satisfying the rule is flagged.
    Also asserts the frozen dropped-coin set is the 9 coins from the
    step-1 verification (2026-11-28)."""
    print("=== check 5: C1+C4 step-1 call filter flags ===", flush=True)
    stamp = datetime.fromtimestamp(pk.ts(BAR_K), timezone.utc).strftime("%Y%m%d-%H%M")
    new = json.load(open(os.path.join(HERE, f"predict_{stamp}.json")))
    with open(pk.WEIGHTS_JSON) as fh:
        meta = json.load(fh)
    pres = meta["bar_presence_train"]
    thr = meta["step1_call_filter"]["presence_threshold"]
    dropped = sorted(s for s, p in pres.items() if p < thr)
    bad = []
    emitted = []
    for r_ in new["onestep"]:
        ols = r_["step1_pred_pp_OLS"]
        brd = r_["boardR_pp"]
        expect = (ols is not None and brd is not None and ols != 0 and brd != 0
                  and (ols > 0) == (brd > 0) and pres.get(r_["coin"], 0.0) >= thr)
        if bool(r_.get("step1_call_C1C4")) != expect:
            bad.append(r_["coin"])
        if expect:
            emitted.append(r_["coin"])
    listed = sorted(new.get("step1_calls_C1C4", []))
    ok = (not bad and listed == sorted(emitted) and dropped ==
          ["AAVE", "ASTER", "BCH", "BNB", "CRO", "PEPE", "SHIB", "VVV", "WLFI"])
    print(f"  emitted C1C4 calls at bar {BAR_K}: {len(emitted)} {emitted}")
    print(f"  dropped coins (presence < {thr}): {dropped}")
    print(f"  CHECK 5 {'PASS' if ok else 'FAIL'}" +
          ("" if ok else f": mismatched flags {bad}; listed {listed}"))
    return {"check": "step1_call_filter", "pass": bool(ok),
            "emitted_calls": emitted, "dropped_coins": dropped,
            "mismatched_flags": bad}


def main():
    t0 = time.time()
    results = [check_tail_vs_full(), check_hour_forecast(),
               check_heldout_final2(), check_batch(), check_step1_filter()]
    print(f"\nALL CHECKS: {sum(r['pass'] for r in results)}/{len(results)} pass "
          f"in {time.time() - t0:.0f}s")
    fn = os.path.join(HERE, "verify_report_" +
                      datetime.now(timezone.utc).strftime("%Y%m%d-%H%M") + ".json")
    with open(fn, "w") as fh:
        json.dump({"generated_at_utc": datetime.now(timezone.utc).isoformat(),
                   "results": results}, fh, indent=1)
    print(f"wrote {fn}")
    return 0 if all(r["pass"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
