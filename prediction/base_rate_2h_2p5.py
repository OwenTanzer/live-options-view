#!/usr/bin/env python3
"""Historical base rate for the 'is there a point in the next 2 hours
where a coin is 2.5% up?' question.

From the predictor cache (1-min closes, backend + API-merged):
over the last 30 days before bar k 2026-11-28T19:16:00Z, sample every
2-hour window starting every 15 minutes. For each coin: fraction of
windows whose maximum close inside the window is >= +2.5% (log pp)
above the window-start close; median maximum excursion. Also the
fraction of windows in which AT LEAST ONE coin hits +2.5%.

A window counts for a coin only if the start close is finite and at
least 60 of the 120 closes inside the window are finite (sparse coins
would otherwise be scored on a handful of bars).

Output: base_rate_2h_2p5_20261128.json in this folder.
"""
import json, os, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pklib as pk

K_TS = pk.ts("2026-11-28T19:16:00Z")
DAYS = 30
THRESH_PP = 2.5
MIN_FINITE_IN_WINDOW = 60
OUT = os.path.join(HERE, "base_rate_2h_2p5_20261128.json")


def main():
    grid, closes, vols, syms = pk.load_cache()
    C = len(syms)
    start_ts = K_TS - DAYS * 86400
    # starts every 15 min, window must end by k
    lo = int(np.searchsorted(grid, start_ts))
    hi = int(np.searchsorted(grid, K_TS - 120 * 60, side="right")) - 1
    starts = [i for i in range(lo, hi + 1) if int(grid[i]) % 900 == 0]
    print(f"window starts: {len(starts)} (every 15 min, "
          f"{DAYS}d before bar k)", flush=True)
    with np.errstate(divide="ignore", invalid="ignore"):
        logc = np.log(closes.astype(np.float64))
    n_win = np.zeros(C, dtype=int)
    n_hit = np.zeros(C, dtype=int)
    max_exc = [[] for _ in range(C)]  # per-coin max excursion per window
    any_hit = 0
    any_n = 0
    for s in starts:
        w = logc[s + 1:s + 121, :] - logc[s, :][None, :]  # (120, C) log rets
        w = w * 100.0  # pp
        finite = np.isfinite(w)
        cnt = finite.sum(axis=0)
        valid = np.isfinite(logc[s, :]) & (cnt >= MIN_FINITE_IN_WINDOW)
        if not valid.any():
            continue
        mx = np.where(finite, w, -np.inf).max(axis=0)
        n_win += valid.astype(int)
        hit = valid & (mx >= THRESH_PP)
        n_hit += hit.astype(int)
        for j in range(C):
            if valid[j]:
                max_exc[j].append(float(mx[j]))
        any_n += 1
        if hit.any():
            any_hit += 1
    rows = []
    for j, s in enumerate(syms):
        med = float(np.median(max_exc[j])) if max_exc[j] else None
        rows.append({
            "coin": s,
            "n_windows": int(n_win[j]),
            "n_hit_ge_2_5pp": int(n_hit[j]),
            "hit_rate_pct": (round(100.0 * n_hit[j] / n_win[j], 2)
                             if n_win[j] else None),
            "median_max_excursion_pp": (round(med, 3) if med is not None else None),
        })
    rows.sort(key=lambda r: -(r["hit_rate_pct"] or -1))
    out = {
        "question": "fraction of 2-hour windows (starts every 15 min, last 30d before 2026-11-28T19:16:00Z) whose max close inside the window is >= +2.5% (log pp) above the window-start close",
        "window_starts": len(starts),
        "min_finite_bars_in_window": MIN_FINITE_IN_WINDOW,
        "at_least_one_coin_hit_rate_pct": round(100.0 * any_hit / any_n, 2) if any_n else None,
        "at_least_one_coin_n_windows": any_n,
        "at_least_one_coin_n_hit": any_hit,
        "per_coin": rows,
    }
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1)
    print(f"wrote {OUT}")
    print(f"at least one coin hits +2.5% in {any_hit}/{any_n} windows "
          f"= {out['at_least_one_coin_hit_rate_pct']}%")
    print("top 5 per-coin hit rates:")
    for r in rows[:5]:
        print(f"  {r['coin']}: {r['hit_rate_pct']}% "
              f"({r['n_hit_ge_2_5pp']}/{r['n_windows']}), "
              f"median max excursion {r['median_max_excursion_pp']}pp")
    print("bottom 3:")
    for r in rows[-3:]:
        print(f"  {r['coin']}: {r['hit_rate_pct']}% "
              f"({r['n_hit_ge_2_5pp']}/{r['n_windows']}), "
              f"median max excursion {r['median_max_excursion_pp']}pp")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
