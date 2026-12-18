#!/usr/bin/env python3
"""Verify the 45m down-fade on a third, earlier window (September 2026).

The 45m down-fade passed both legs on FINAL (63.67%, n=245) and FINAL2
(62.98%, n=497) — the only horizon where the down-fade passed. Before
calling it a fix, check it on a window that was neither train (October)
nor test (November): fit m on August, test on September. If it holds
there too, it is a real pattern; if it is ~50%, it is a November
artifact. Also runs the 15m horizon as a control (it failed in November).

  python3 verify_fade_sept.py
"""
import json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_fade_fix import rolling_std, score, ts, LIQUID

HERE = os.path.dirname(os.path.abspath(__file__))
WIN = {5: 8640, 15: 2880, 30: 1440, 45: 960, 60: 720}
FIT = ("2026-08-01T00:00:00Z", "2026-08-31T23:59:59Z")
TEST = ("2026-09-01T00:00:00Z", "2026-09-30T23:59:59Z")


def main():
    d = np.load(os.path.join(HERE, "bars_multi.npz"))
    syms = [str(s) for s in d["syms"]]
    liq = np.array([s in LIQUID for s in syms])
    out = {}
    for H in (45, 15, 5):
        grid = d[f"grid_{H}"]
        closes = d[f"close_{H}"]
        rets = np.full_like(closes, np.nan)
        rets[1:] = (closes[1:] - closes[:-1]) / closes[:-1] * 100.0
        sig = rolling_std(rets, WIN[H])
        down = (rets < -2.0 * sig)
        y = np.full_like(rets, np.nan)
        y[:-1] = rets[1:]
        ft = (grid >= ts(FIT[0])) & (grid <= ts(FIT[1]))
        te = (grid >= ts(TEST[0])) & (grid <= ts(TEST[1]))
        m = float(np.nanmean(y[ft[:, None] & down]))
        print(f"--- H={H}m (August m_down={m:+.4f}pp) ---")
        out[str(H)] = {"m_down_pp": round(m, 4), "tests": {}}
        for scope, sel in (("all", np.ones_like(liq)), ("liquid", liq)):
            pred = np.where(te[:, None] & down & sel[None, :], m, np.nan)
            mm = score(pred, y)
            cov = float(((te[:, None] & down) & sel[None, :]).sum() /
                        max(1, (te[:, None] & sel[None, :]).sum()) * 100.0)
            out[str(H)]["tests"][f"SEPT_down_{scope}"] = {**mm,
                                                         "coverage_pct": round(cov, 2)}
            print(f"  SEPT_down_{scope}: n={mm['n']} dir {mm['direction_pct']}% "
                  f"(cond {mm['cond_direction_pct']}%) "
                  f"MAE {mm['mae_pp']} vs zero {mm['mae_zero_pp']} "
                  f"({mm['mae_vs_zero_pct']:+.1f}%) cov {cov:.2f}%")
    fn = os.path.join(HERE, "verify_fade_sept_20261128.json")
    json.dump(out, open(fn, "w"), indent=1)
    print(f"\nwrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
