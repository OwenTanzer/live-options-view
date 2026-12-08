#!/usr/bin/env python3
"""Backtest the chain-sum horizon predictions (the new method) on the
held-out windows FINAL (Nov 1-10) and FINAL2 (Nov 11-28), and time the
chain-making.

  python3 backtest_chains.py                 # FINAL + FINAL2, stride 15
  python3 backtest_chains.py --stride 30     # coarser sampling
  python3 backtest_chains.py --windows FINAL # one window only

Method: for each sampled bar k (every `stride` minutes), the 60-step
batch chain gives the prefix sums pred_Hmin for H in (5, 15, 30, 45,
60) — the new method's horizon predictions, made from the compiled
1-min data. Actuals come from the same 1-min cache:
actual_H = (close[k+H] - close[k]) / close[k] * 100. A row is scored
only when the prediction and both closes are finite (missing actuals
are never counted as misses). Legs, as in rounds 1-7: plain-sign
direction vs 50%, and MAE vs predicting no change (zero).

Timing is a headline deliverable: each batch run's wall time and its
component timings (cache load, tail features, chain loop) are
recorded, plus the per-chain cost. The batch path is the verified
one (verify.py check 4: batch == single-bar runs), so the chains
scored here are the same chains predict.py makes live.
"""
import argparse, glob, json, os, subprocess, sys, time
from datetime import datetime, timezone
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pklib as pk

HERE = os.path.dirname(os.path.abspath(__file__))
OUTDIR = os.path.join(HERE, "backtest_chains")
HORIZONS = (5, 15, 30, 45, 60)
VARIANTS = ("SIGNOLS", "OLS")
CHUNKS = {
    "FINAL": ("2026-11-01T00:00:00Z", "2026-11-10T22:00:00Z"),
    "FINAL2a": ("2026-11-11T00:00:00Z", "2026-11-19T22:00:00Z"),
    "FINAL2b": ("2026-11-20T00:00:00Z", "2026-11-28T21:00:00Z"),
}


def run_batch(chunk, start, end, stride, steps):
    """Run one batch chunk; returns (output json path, wall seconds,
    timings dict from the batch output)."""
    os.makedirs(OUTDIR, exist_ok=True)
    before = set(glob.glob(os.path.join(OUTDIR, "batch_*.json")))
    cmd = [sys.executable, "predict.py", "batch",
           "--bars", f"{start}..{end}",
           "--stride", str(stride), "--steps", str(steps),
           "--no-fetch", "--out", OUTDIR]
    t0 = time.monotonic()
    r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True)
    wall = time.monotonic() - t0
    print(f"--- batch {chunk} ({start}..{end}, stride {stride}, "
          f"{steps} steps): {wall:.2f}s wall, exit {r.returncode} ---")
    print(r.stdout, end="")
    if r.stderr.strip():
        print(r.stderr, end="")
    if r.returncode != 0:
        raise SystemExit(f"batch {chunk} failed")
    after = set(glob.glob(os.path.join(OUTDIR, "batch_*.json")))
    new = sorted(after - before)
    if not new:
        # fall back to the newest file (re-run of an identical range)
        new = [max(after, key=os.path.getmtime)]
    fn = new[-1]
    d = json.load(open(fn))
    return fn, wall, d.get("timings_s", {}), d


def score_chunk(d, grid, closes, syms):
    """Score one batch output. Returns per-horizon aggregates and the
    raw prediction/actual arrays (for pooling)."""
    results = d["results"]
    B = len(results)
    C = len(syms)
    sym_idx = {s: j for j, s in enumerate(syms)}
    # bar k grid indices
    ks = np.array([int(np.searchsorted(
        grid, pk.ts(r["bar_k_utc"]))) for r in results], dtype=np.int64)
    pred = {(H, v): np.full((B, C), np.nan)
            for H in HORIZONS for v in VARIANTS}
    for bi, r in enumerate(results):
        for row in r["onestep"]:
            j = sym_idx[row["coin"]]
            for H in HORIZONS:
                for v in VARIANTS:
                    val = row.get(f"pred_{H}min_pp_{v}")
                    if val is not None:
                        pred[(H, v)][bi, j] = val
    actual = {}
    for H in HORIZONS:
        a = np.full((B, C), np.nan)
        c0 = closes[ks]
        c1 = closes[ks + H]
        ok = np.isfinite(c0) & np.isfinite(c1) & (c0 != 0)
        a[ok] = (c1[ok] - c0[ok]) / c0[ok] * 100.0
        actual[H] = a
    return {"ks": ks, "pred": pred, "actual": actual, "n_bars": B}


def metrics(pred, actual):
    """Direction + MAE legs for one (prediction, actual) pair."""
    ok = np.isfinite(pred) & np.isfinite(actual)
    n = int(ok.sum())
    if n == 0:
        return {"n": 0}
    p, a = pred[ok], actual[ok]
    direction = float((np.sign(p) == np.sign(a)).mean() * 100.0)
    moving = a != 0
    cond = float((np.sign(p[moving]) == np.sign(a[moving])).mean() * 100.0) \
        if moving.any() else None
    mae = float(np.mean(np.abs(p - a)))
    mae_zero = float(np.mean(np.abs(a)))
    return {"n": n, "direction_pct": round(direction, 2),
            "cond_direction_pct": (None if cond is None else round(cond, 2)),
            "mae_pp": round(mae, 4), "mae_zero_pp": round(mae_zero, 4),
            "mae_vs_zero_pct": round(100.0 * (mae_zero - mae) / mae_zero, 2)
            if mae_zero > 0 else None,
            "mean_pred_pp": round(float(np.mean(p)), 4),
            "mean_actual_pp": round(float(np.mean(a)), 4)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stride", type=int, default=15)
    ap.add_argument("--steps", type=int, default=60)
    ap.add_argument("--windows", nargs="+", default=["FINAL", "FINAL2"],
                    help="FINAL and/or FINAL2 (FINAL2 = FINAL2a + FINAL2b)")
    args = ap.parse_args()
    t_all = time.monotonic()

    chunks = []
    for w in args.windows:
        if w == "FINAL":
            chunks.append("FINAL")
        elif w == "FINAL2":
            chunks += ["FINAL2a", "FINAL2b"]
        elif w in CHUNKS:
            chunks.append(w)
        else:
            ap.error(f"unknown window {w}")
    chunks = sorted(set(chunks), key=list(CHUNKS).index)

    grid, closes, vols, syms = pk.load_cache()
    print(f"cache: {len(grid)} rows x {len(syms)} coins", flush=True)

    pooled = {"FINAL": [], "FINAL2": []}
    timings = []
    per_chunk = {}
    for chunk in chunks:
        start, end = CHUNKS[chunk]
        fn, wall, bt, d = run_batch(chunk, start, end, args.stride,
                                    args.steps)
        window = "FINAL" if chunk == "FINAL" else "FINAL2"
        sc = score_chunk(d, grid, closes, syms)
        pooled[window].append(sc)
        per_chunk[chunk] = {"file": os.path.basename(fn), "n_bars": sc["n_bars"],
                            "wall_s": round(wall, 2), "batch_timings_s": bt,
                            "chain_s_per_bar": (round(bt["chain_steps_s"] / sc["n_bars"], 4)
                                                if bt.get("chain_steps_s") else None)}
        timings.append((chunk, wall, bt))
        print(f"scored {chunk}: {sc['n_bars']} bars", flush=True)

    # ---- aggregate per window (pool chunks) ----
    out = {"windows": {}, "timings": {}, "generated_at_utc":
           datetime.now(timezone.utc).isoformat(),
           "method": "chain prefix sums from predict.py batch (stride "
           f"{args.stride}, {args.steps} steps, --no-fetch)",
           "horizons": list(HORIZONS), "variants": list(VARIANTS)}
    for window, scs in pooled.items():
        if not scs:
            continue
        B = sum(s["n_bars"] for s in scs)
        agg = {}
        for H in HORIZONS:
            for v in VARIANTS:
                P = np.concatenate([s["pred"][(H, v)] for s in scs], axis=0)
                A = np.concatenate([s["actual"][H] for s in scs], axis=0)
                agg[f"{H}min_{v}"] = metrics(P, A)
        # per-coin 45m direction (pooled)
        per_coin = {}
        for v in VARIANTS:
            P = np.concatenate([s["pred"][(45, v)] for s in scs], axis=0)
            A = np.concatenate([s["actual"][45] for s in scs], axis=0)
            for j, s in enumerate(syms):
                m = metrics(P[:, j], A[:, j])
                if m["n"]:
                    per_coin.setdefault(s, {})[v] = m
        agg["per_coin_45min"] = per_coin
        out["windows"][window] = {"n_bars": B, "n_coins": len(syms),
                                  "metrics": agg}
    # pooled across both windows
    all_scs = [s for scs in pooled.values() for s in scs]
    if len(pooled) > 1 and all_scs:
        agg = {}
        for H in HORIZONS:
            for v in VARIANTS:
                P = np.concatenate([s["pred"][(H, v)] for s in all_scs], axis=0)
                A = np.concatenate([s["actual"][H] for s in all_scs], axis=0)
                agg[f"{H}min_{v}"] = metrics(P, A)
        out["windows"]["POOLED"] = {"n_bars": sum(s["n_bars"] for s in all_scs),
                                    "n_coins": len(syms), "metrics": agg}
    out["timings"] = {"per_chunk": per_chunk,
                      "total_wall_s": round(time.monotonic() - t_all, 2)}
    fn = os.path.join(HERE, "backtest_chains_20261128.json")
    with open(fn, "w") as fh:
        json.dump(out, fh, indent=1)

    # ---- print the table ----
    print("\n=== backtest: chain-sum horizons (direction % / MAE vs zero) ===")
    for window, w in out["windows"].items():
        print(f"--- {window} (n_bars={w['n_bars']}) ---")
        for H in HORIZONS:
            for v in VARIANTS:
                m = w["metrics"][f"{H}min_{v}"]
                if m["n"] == 0:
                    print(f"  {H}m {v}: no scored rows")
                    continue
                print(f"  {H}m {v}: n={m['n']} dir {m['direction_pct']}% "
                      f"(cond {m['cond_direction_pct']}%) MAE {m['mae_pp']} "
                      f"vs zero {m['mae_zero_pp']} "
                      f"({m['mae_vs_zero_pct']:+.2f}% vs zero)")
    print("\n=== timing ===")
    for chunk, wall, bt in timings:
        print(f"  {chunk}: wall {wall:.2f}s  (cache {bt.get('cache_load_s')}s, "
              f"features {bt.get('tail_features_s')}s, "
              f"chain loop {bt.get('chain_steps_s')}s)")
    print(f"TOTAL wall: {out['timings']['total_wall_s']}s")
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
