#!/usr/bin/env python3
"""Variant H (24h backtest loop) — down-fade at the 1-minute scale.

The down-fade is the only verified new rule (passes at 5/15/45m,
fails at 30/60m). This tests it at the 1-minute scale, the primary
timeframe: after a >2-sigma DOWN 1-min bar (sigma = trailing-30-day
std of the coin's own 1-min returns, past-only), predict the next
1-min bar up by +m (m = mean next-bar return after down-fires,
fitted May-October). Scored on FINAL/FINAL2, both legs, all coins
and liquid-only. Uses the compiled 1-min cache (cache_1min.npz)
directly, not the derived bars.
"""
import json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_fade_fix_longtrain as fl
import pklib as pk

HERE = os.path.dirname(os.path.abspath(__file__))
WIN_1MIN = 30 * 24 * 60  # 30 days of 1-min bars


def main():
    grid, closes, vols, syms = pk.load_cache()
    liq = np.array([s in fl.LIQUID for s in syms])
    rets = np.full_like(closes, np.nan)
    rets[1:] = (closes[1:] - closes[:-1]) / closes[:-1] * 100.0
    sig = fl.rolling_std(rets, WIN_1MIN)
    down = (rets < -2.0 * sig)
    up = (rets > 2.0 * sig)
    y = np.full_like(rets, np.nan)
    y[:-1] = rets[1:]
    t_train = (fl.ts(fl.TRAIN[0]), fl.ts(fl.TRAIN[1]))
    tr = (grid >= t_train[0]) & (grid <= t_train[1])
    m_down = float(np.nanmean(y[tr[:, None] & down])) \
        if np.any(tr[:, None] & down) else np.nan
    m_up = float(np.nanmean(y[tr[:, None] & up])) \
        if np.any(tr[:, None] & up) else np.nan
    print(f"1-min down-fade (train m_down={m_down:+.4f}pp, "
          f"m_up={m_up:+.4f}pp; grid bars {len(grid)})")
    out = {"variant": "down-fade-1min",
           "method": ("down-fade at 1-min: after a >2-sigma down 1-min bar "
                      "(trailing-30d sigma, past-only), predict the next "
                      "1-min bar up by m (fitted May-October)"),
           "m_down_pp": round(m_down, 4), "m_up_pp": round(m_up, 4),
           "tests": {}}
    for name, (a, b) in fl.TESTS.items():
        te = (grid >= fl.ts(a)) & (grid <= fl.ts(b))
        for side, mask, m in (("down", down, m_down), ("up", up, m_up)):
            fired = te[:, None] & mask
            for scope, sel in (("all", np.ones_like(liq)),
                               ("liquid", liq)):
                pred = np.where(fired & sel[None, :], m, np.nan)
                mm = fl.score(pred, y)
                cov = float((fired & sel[None, :]).sum() /
                            max(1, (te[:, None] & sel[None, :]).sum()) * 100.0)
                key = f"{name}_{side}_{scope}"
                out["tests"][key] = {**mm, "coverage_pct": round(cov, 2)}
                print(f"  {key}: n={mm['n']} dir {mm['direction_pct']}% "
                      f"(cond {mm['cond_direction_pct']}%) MAE {mm['mae_pp']} "
                      f"vs zero {mm['mae_zero_pp']} "
                      f"({mm['mae_vs_zero_pct']:+.1f}%) cov {cov:.2f}%")
    fn = os.path.join(HERE, "test_fade_1min_20261128.json")
    json.dump(out, open(fn, "w"), indent=1)
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
