#!/usr/bin/env python3
"""Variant G (24h backtest loop) — 60-min continuation after a 2-bar run.

Round 8 (1-min) found continuation falls as a move is covered — the
middle of a move is a coin flip. This tests the 1-hour analogue on
the derived 60-min bars: after two consecutive same-sign 60-min bars,
does the third bar continue in the same direction? Prediction: the
next bar continues with magnitude m (mean next-bar return after
2-bar runs, fitted on October train only). Scored on FINAL/FINAL2,
both legs (direction vs 50%, MAE vs predicting no change), all coins
and liquid-only. A fade version (predict the opposite sign) is scored
as a comparison — if continuation fails and the fade passes, the
60-min move mean-reverts.
"""
import json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import direct_horizons as dh

HERE = os.path.dirname(os.path.abspath(__file__))
H = 60
LIQUID = {"ADA", "AVAX", "BTC", "DOGE", "ENA", "ETH", "HBAR", "HYPE",
          "LINK", "LTC", "NEAR", "ONDO", "QNT", "SOL", "SUI", "TAO",
          "UNI", "XLM", "XRP", "ZEC"}


def score(pred, act):
    return dh.metrics(pred, act)


def main():
    d = np.load(os.path.join(HERE, "bars_multi.npz"))
    syms = [str(s) for s in d["syms"]]
    liq = np.array([s in LIQUID for s in syms])
    grid = d[f"grid_{H}"]
    closes = d[f"close_{H}"]
    rets = np.full_like(closes, np.nan)
    rets[1:] = (closes[1:] - closes[:-1]) / closes[:-1] * 100.0
    # run flag at bar k: rets[k-1] and rets[k] same non-zero sign
    run = (np.sign(rets[1:]) == np.sign(rets[:-1])) & (rets[1:] != 0) \
        & np.isfinite(rets[1:]) & np.isfinite(rets[:-1])
    run = np.vstack([np.zeros((1, rets.shape[1]), dtype=bool), run])
    # target: rets[k+1]
    y = np.full_like(rets, np.nan)
    y[:-1] = rets[1:]
    t_train = (dh.ts(dh.TRAIN[0]), dh.ts(dh.TRAIN[1]))
    tr = (grid >= t_train[0]) & (grid <= t_train[1])
    m_cont = float(np.nanmean(y[tr[:, None] & run])) if np.any(tr[:, None] & run) else np.nan
    # mean next-bar return after a 2-bar run, signed by the run direction:
    # use the signed mean (continuation magnitude) — fit on train only
    signed = np.where(np.sign(rets) > 0, y, -y)
    m_mag = float(np.nanmean(signed[tr[:, None] & run])) if np.any(tr[:, None] & run) else np.nan
    print(f"train 2-bar runs: {int((tr[:, None] & run).sum())}, "
          f"mean next return {m_cont:+.4f}pp, signed magnitude {m_mag:+.4f}pp")
    out = {"variant": "60m-continuation-after-2bar-run",
           "method": ("after two consecutive same-sign 60-min bars, predict "
                      "the next bar continues with magnitude m (signed mean "
                      "next-bar return after 2-bar runs, October train)"),
           "m_next_pp_train": round(m_cont, 4),
           "m_magnitude_pp_train": round(m_mag, 4),
           "tests": {}}
    for name, (a, b) in dh.TESTS.items():
        te = (grid >= dh.ts(a)) & (grid <= dh.ts(b))
        fired = te[:, None] & run
        for scope, sel in (("all", np.ones_like(liq)),
                           ("liquid", liq)):
            pred = np.where(fired & sel[None, :],
                            np.sign(rets) * m_mag, np.nan)
            mm = score(pred.ravel(), y.ravel())
            pred_fade = np.where(fired & sel[None, :],
                                 -np.sign(rets) * m_mag, np.nan)
            mm_fade = score(pred_fade.ravel(), y.ravel())
            print(f"  {name} {scope}: continuation n={mm['n']} dir "
                  f"{mm['direction_pct']}% MAE {mm['mae_pp']} vs zero "
                  f"{mm['mae_zero_pp']} | fade n={mm_fade['n']} dir "
                  f"{mm_fade['direction_pct']}% MAE {mm_fade['mae_pp']}")
            out["tests"][f"{name}_{scope}"] = {
                "continuation": mm, "fade": mm_fade,
                "coverage_pct": round(float((fired & sel[None, :]).sum() /
                    max(1, (te[:, None] & sel[None, :]).sum()) * 100.0), 2)}
    fn = os.path.join(HERE, "test_60m_continuation_20261128.json")
    json.dump(out, open(fn, "w"), indent=1)
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
