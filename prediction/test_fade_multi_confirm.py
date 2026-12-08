#!/usr/bin/env python3
"""Down-fade fix candidate (candidate 5) — backtest under the strict harness.

The derived-bars pattern work found a real descriptive pattern: after a
>2 sigma DOWN bar, the next bar reverses 55-59% (mean next return +0.017pp
at 5m rising to +0.186pp at 60m); the UP side does not fade. This tests it
as a predictor: emit a call (+m, m fitted on train) only after a >2 sigma
down bar, and score it under the harness (direction + MAE vs zero, on the
fired rows only, FINAL/FINAL2).

Past-only throughout: sigma is the trailing-30-day std of the coin's own
returns over bars strictly before the signal bar (bar-count window, NaN
aware); m is the mean next-bar return after down-fires fitted on October
2026 only. The pattern report used full-history sigma (hindsight) for the
threshold; this test re-derives it past-only.

Also tests the UP side (predict down after a >2 sigma up bar) as a
negative control — the pattern work says it does not fade.

  python3 test_fade_fix.py
"""
import json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

HERE = os.path.dirname(os.path.abspath(__file__))
HORIZONS = (5, 15, 30, 45, 60)
# bars in 30 days per horizon
WIN = {5: 8640, 15: 2880, 30: 1440, 45: 960, 60: 720}
MIN_BARS = 100
TRAIN = ("2026-05-01T00:00:00Z", "2026-10-31T23:59:59Z")  # long train: stabilises m
TESTS = {"FINAL": ("2026-11-01T00:00:00Z", "2026-11-11T23:59:59Z"),
         "FINAL2": ("2026-11-11T00:00:00Z", "2026-11-28T23:59:59Z")}
# liquid set: the 20 coins kept by the C1+C4 bar-presence filter
LIQUID = {"ADA", "AVAX", "BTC", "DOGE", "ENA", "ETH", "HBAR", "HYPE",
          "LINK", "LTC", "NEAR", "ONDO", "QNT", "SOL", "SUI", "TAO",
          "UNI", "XLM", "XRP", "ZEC"}


def ts(s):
    from datetime import datetime
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def rolling_std(r, W, min_bars=MIN_BARS):
    """Trailing std over the previous W bars (strictly before bar i).
    r: (n, C) with NaN for missing. Returns (n, C) std, NaN where < min_bars
    finite returns in the window."""
    n, C = r.shape
    rf = np.where(np.isfinite(r), r, 0.0)
    cnt = np.isfinite(r).astype(np.float64)
    cs = np.concatenate([np.zeros((1, C)), np.cumsum(rf, axis=0)], axis=0)
    cs2 = np.concatenate([np.zeros((1, C)), np.cumsum(rf * rf, axis=0)], axis=0)
    cc = np.concatenate([np.zeros((1, C)), np.cumsum(cnt, axis=0)], axis=0)
    # window for bar i is bars [i-W, i) -> cumsum indices [i-W, i)
    lo = np.maximum(0, np.arange(n) - W)
    hi = np.arange(n)
    s = cs[hi] - cs[lo]
    s2 = cs2[hi] - cs2[lo]
    c = cc[hi] - cc[lo]
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = np.where(c > 0, s / np.maximum(c, 1), np.nan)
        var = np.where(c > 1, (s2 - c * mean * mean) / np.maximum(c - 1, 1), np.nan)
    std = np.sqrt(np.where(var > 0, var, np.nan))
    std = np.where(c >= min_bars, std, np.nan)
    return std


def score(pred, act):
    ok = np.isfinite(pred) & np.isfinite(act)
    n = int(ok.sum())
    if n == 0:
        return {"n": 0}
    p, a = pred[ok], act[ok]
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
            if mae_zero > 0 else None}


def main():
    d = np.load(os.path.join(HERE, "bars_multi.npz"))
    # multi-horizon confirmation: 15m fade fires, mapped to 45m bars
    c15 = d["close_15"]
    r15 = np.full_like(c15, np.nan)
    r15[1:] = (c15[1:] - c15[:-1]) / c15[:-1] * 100.0
    sig15 = rolling_std(r15, WIN[15])
    fire15 = (r15 < -2.0 * sig15)
    syms = [str(s) for s in d["syms"]]
    liq = np.array([s in LIQUID for s in syms])
    t_train = (ts(TRAIN[0]), ts(TRAIN[1]))
    out = {"train_window": TRAIN, "sigma": "trailing 30d (bar-count window, past-only)",
           "horizons": {}}
    for H in HORIZONS:
        grid = d[f"grid_{H}"]
        closes = d[f"close_{H}"]
        rets = np.full_like(closes, np.nan)
        rets[1:] = (closes[1:] - closes[:-1]) / closes[:-1] * 100.0
        sig = rolling_std(rets, WIN[H])
        # signal bar k: rets[k] vs sigma[k] (sigma over bars < k).
        # target: rets[k+1]. Fire when rets[k] < -2*sigma[k] (DOWN) or
        # rets[k] > +2*sigma[k] (UP, negative control).
        down = (rets < -2.0 * sig)
        up = (rets > 2.0 * sig)
        if H == 45:
            # confirm with the 15m fade: any of the three 15m bars
            # inside this 45m bar fired the 15m down-fade
            fire45_15 = np.zeros_like(down)
            n45 = down.shape[0]
            n15 = fire15.shape[0]
            for i in range(n45):
                j0 = 3 * i
                if j0 + 2 < n15:
                    fire45_15[i] = np.any(fire15[j0:j0 + 3], axis=0)
            down = down & fire45_15
        # target aligned to the signal bar: y[k] = rets[k+1]
        y = np.full_like(rets, np.nan)
        y[:-1] = rets[1:]
        tr = (grid >= t_train[0]) & (grid <= t_train[1])
        # fit m on train: mean next-bar return after down-fires / up-fires
        m_down = float(np.nanmean(y[tr[:, None] & down])) \
            if np.any(tr[:, None] & down) else np.nan
        m_up = float(np.nanmean(y[tr[:, None] & up])) \
            if np.any(tr[:, None] & up) else np.nan
        print(f"--- H={H}m (train m_down={m_down:+.4f}pp, m_up={m_up:+.4f}pp) ---")
        out["horizons"][str(H)] = {"m_down_pp": round(m_down, 4),
                                   "m_up_pp": round(m_up, 4), "tests": {}}
        for name, (a, b) in TESTS.items():
            te = (grid >= ts(a)) & (grid <= ts(b))
            for side, mask, m in (("down", down, m_down), ("up", up, m_up)):
                fired = te[:, None] & mask
                for scope, sel in (("all", np.ones_like(liq)),
                                   ("liquid", liq)):
                    pred = np.where(fired & sel[None, :], m, np.nan)
                    mm = score(pred, y)
                    # coverage: fired rows / all test rows in scope
                    cov = float((fired & sel[None, :]).sum() /
                                max(1, (te[:, None] & sel[None, :]).sum()) * 100.0)
                    key = f"{name}_{side}_{scope}"
                    out["horizons"][str(H)]["tests"][key] = {
                        **mm, "coverage_pct": round(cov, 2)}
                    print(f"  {key}: n={mm['n']} dir {mm['direction_pct']}% "
                          f"(cond {mm['cond_direction_pct']}%) "
                          f"MAE {mm['mae_pp']} vs zero {mm['mae_zero_pp']} "
                          f"({mm['mae_vs_zero_pct']:+.1f}%) cov {cov:.2f}%")
    fn = os.path.join(HERE, "test_fade_multi_confirm_20261128.json")
    json.dump(out, open(fn, "w"), indent=1)
    print(f"\nwrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
