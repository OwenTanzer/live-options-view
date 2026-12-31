#!/usr/bin/env python3
"""Run the whole pipeline — compile the 1-minute data, derive the
5/15/30/45/60-minute bars from it, make the predictions — and time it
against the 30-second budget.

  python3 run_pipeline.py            # incremental pipeline (the budget path)
  python3 run_pipeline.py --full     # one-time full rebuild (NOT the budget path)

The budget path is incremental by design: the 1-minute cache and the
derived-bars store persist between runs, so each run only compiles the
new minutes and re-derives the tail. The one-time full build
(compile --full + derive --full) reads all backend JSONs and costs
~40s + ~10s; it is not part of the budget.
"""
import json, os, subprocess, sys, time, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

HERE = os.path.dirname(os.path.abspath(__file__))
BUDGET_S = 30.0
HORIZONS = (5, 15, 30, 45, 60)


def run_stage(name, cmd):
    t0 = time.monotonic()
    r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True)
    dt = time.monotonic() - t0
    print(f"--- {name}: {dt:.2f}s (exit {r.returncode}) ---")
    print(r.stdout, end="")
    if r.stderr.strip():
        print(r.stderr, end="")
    if r.returncode != 0:
        raise SystemExit(f"stage {name} failed (exit {r.returncode})")
    return dt


# Down-fade rule (verified 2026-11-28, test_fade_fix.py): after a >2 sigma
# DOWN bar, the next bar reverses — it passes both legs (direction + MAE
# vs zero) on FINAL, FINAL2 and September at 5m, 15m and 45m, and fails
# at 30m/60m. m is the mean next-bar return after down-fires fitted on
# May-October 2026 (long train — a single-month fit flips sign at 15m/30m).
# Sigma is the trailing-30-day std over bars strictly before the signal
# bar (past-only). The UP side does not fade (negative control).
DOWN_FADE_M = {5: 0.0229, 15: 0.0332, 45: 0.0873}
DOWN_FADE_WIN = {5: 8640, 15: 2880, 45: 960}


def down_fade_calls():
    """Return [(H, coin, m_pp)] where the coin's last settled H-bar was a
    >2 sigma down move. Past-only throughout."""
    import numpy as np
    d = np.load(os.path.join(HERE, "bars_multi.npz"))
    syms = [str(s) for s in d["syms"]]
    calls = []
    for H in (5, 15, 45):
        closes = d[f"close_{H}"]
        rets = np.full_like(closes, np.nan)
        rets[1:] = (closes[1:] - closes[:-1]) / closes[:-1] * 100.0
        W = DOWN_FADE_WIN[H]
        for j, s in enumerate(syms):
            finite = np.where(np.isfinite(closes[:, j]))[0]
            if len(finite) < 2:
                continue
            k = int(finite[-1])  # the coin's last settled bar
            if k < 1:
                continue
            lo = max(0, k - W)
            window = rets[lo:k, j]
            window = window[np.isfinite(window)]
            if len(window) < 100:
                continue
            sd = float(np.std(window, ddof=1))
            r_k = float(rets[k, j])
            if sd > 0 and np.isfinite(r_k) and r_k < -2.0 * sd:
                calls.append((H, s, DOWN_FADE_M[H]))
    return calls


def main():
    full = "--full" in sys.argv
    t_all = time.monotonic()
    stages = {}

    ccmd = [sys.executable, "compile_1min.py"]
    dcmd = [sys.executable, "derive_horizons.py"]
    if full:
        ccmd.append("--full")
        dcmd.append("--full")
    stages["compile_1min"] = run_stage("compile_1min", ccmd)
    stages["derive_horizons"] = run_stage("derive_horizons", dcmd)
    stages["predict"] = run_stage(
        "predict (--no-fetch, 60-step chain)",
        [sys.executable, "predict.py", "--no-fetch", "--steps", "60",
         "chain"])

    # validated predictions from the newest predict file: the step-1
    # C1+C4 calls only. The chain-sum horizon tops are NOT forecasts
    # (backtest 2026-11-28: direction at chance, MAE 2-4x zero; the
    # narrowing was applied 2026-11-28).
    fn = max(glob.glob(os.path.join(HERE, "predict_*.json")),
             key=os.path.getmtime)
    d = json.load(open(fn))
    print(f"--- validated predictions ({os.path.basename(fn)}) ---")
    calls = d.get("step1_calls_C1C4", [])
    print(f"  step-1 C1+C4 calls ({len(calls)}): "
          f"{', '.join(calls) or 'none'}")
    for r in d["onestep"]:
        if r["coin"] in calls:
            print(f"    {r['coin']}: step-1 OLS "
                  f"{r['step1_pred_pp_OLS']:+.4f}pp "
                  f"(board {r['boardR_pp']:+.4f}pp)")
    print("  chain-sum 5/15/30/45/60-min tops: NOT presented as forecasts "
          "(horizon_chain_sums_validated=false in the JSON)")
    # down-fade calls from the latest derived bars (verified rule)
    try:
        fade = down_fade_calls()
    except Exception as e:
        fade = []
        print(f"  down-fade: unavailable ({e})")
    if fade:
        print(f"  down-fade calls ({len(fade)}):")
        for H, coin, m in fade:
            print(f"    {H}m {coin}: predict +{m:.4f}pp "
                  f"(last bar was a >2 sigma down move)")
    else:
        print("  down-fade calls: none (no >2 sigma down bar on 5/15/45m)")

    total = time.monotonic() - t_all
    print(f"\nPIPELINE TOTAL: {total:.2f}s  (stages: "
          + ", ".join(f"{k} {v:.2f}s" for k, v in stages.items()) + ")")
    verdict = "PASS" if total < BUDGET_S else "FAIL"
    print(f"BUDGET {BUDGET_S:.0f}s: {verdict} "
          f"({'under' if total < BUDGET_S else 'over'} by "
          f"{abs(BUDGET_S - total):.2f}s)")
    return 0 if total < BUDGET_S else 1


if __name__ == "__main__":
    raise SystemExit(main())
