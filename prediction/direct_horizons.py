#!/usr/bin/env python3
"""Direct per-horizon models on the DERIVED bars — fix candidate 3.

The chain sums failed (direction chance, MAE 2-4x zero) and the
C1+C4 gate does not transfer to them (see test_fixes_chains.py).
This tests the remaining candidate: fit a direct model for each
horizon H (5/15/30/45/60) on the derived H-min bars themselves
(bars_multi.npz), instead of chaining 1-min steps.

Features (past-only, from bars <= k, per coin):
  f1 own lag-1 return, f2 board lag-1 return (cross-coin mean),
  f3 BTC lag-1 return, f4 own lag-1 |return|, f5 log volume ratio
  (vol[k] / median vol last 20 bars), f6 own lag-2 return.
Target: the next H-min bar's return (close[k+1] - close[k]) / close[k].
Model: pooled ridge (lambda=10), features standardised on train,
unpenalised intercept. Train = October 2026 only (fully held out
from both test windows — unlike the frozen chain weights, whose
train overlaps FINAL). Test = FINAL (Nov 1-10) and FINAL2 (Nov 11-28).
Legs: plain-sign direction vs 50%, MAE vs predicting no change.

  python3 direct_horizons.py
"""
import json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

HERE = os.path.dirname(os.path.abspath(__file__))
HORIZONS = (5, 15, 30, 45, 60)
LAM = 10.0
TRAIN = ("2026-10-01T00:00:00Z", "2026-10-31T23:59:59Z")
TESTS = {"FINAL": ("2026-11-01T00:00:00Z", "2026-11-10T23:59:59Z"),
         "FINAL2": ("2026-11-11T00:00:00Z", "2026-11-28T23:59:59Z")}


def ts(s):
    from datetime import datetime, timezone
    return int(datetime.fromisoformat(s.replace("Z", "+00:00"))
               .timestamp())


def build_features(closes, vols, grid, btc_j):
    """Return X (n_bars, C, 6) and y (n_bars, C) for one horizon.
    Row i predicts the return from bar i to bar i+1, using bars <= i.
    """
    rets = np.full_like(closes, np.nan)
    rets[1:] = (closes[1:] - closes[:-1]) / closes[:-1] * 100.0
    # board return per bar (cross-coin mean, NaN-aware)
    with np.errstate(invalid="ignore"):
        board = np.nanmean(np.where(np.isfinite(rets), rets, np.nan), axis=1)
    n, C = closes.shape
    X = np.full((n, C, 6), np.nan)
    # f1 own lag-1, f2 board lag-1, f3 BTC lag-1, f4 own lag-1 |ret|
    X[1:, :, 0] = rets[:-1]
    X[1:, :, 1] = board[:-1, None]
    X[1:, :, 2] = rets[:-1, btc_j][:, None]
    X[1:, :, 3] = np.abs(rets[:-1])
    # f5 log volume ratio vs median of last 20 bars (incl. current)
    lvr = np.full_like(closes, np.nan)
    for i in range(n):
        lo = max(0, i - 19)
        med = np.nanmedian(vols[lo:i + 1], axis=0)
        ok = np.isfinite(vols[i]) & np.isfinite(med) & (med > 0) & (vols[i] > 0)
        lvr[i, ok] = np.log(vols[i, ok] / med[ok])
    X[:, :, 4] = lvr
    # f6 own lag-2 return
    X[2:, :, 5] = rets[:-2]
    y = np.full((n, C), np.nan)
    y[:-1] = rets[1:]
    return X, y


def ridge_fit(X, y, lam=LAM):
    """X (n, p) standardised inside; returns (mu, sd, w, b)."""
    mu = np.nanmean(X, axis=0)
    sd = np.nanstd(X, axis=0)
    sd = np.where(sd > 0, sd, 1.0)
    Xs = (X - mu) / sd
    # intercept via centring y
    ybar = np.mean(y)
    yc = y - ybar
    A = Xs.T @ Xs + lam * np.eye(X.shape[1])
    w = np.linalg.solve(A, Xs.T @ yc)
    return mu, sd, w, ybar


def metrics(p, a):
    ok = np.isfinite(p) & np.isfinite(a)
    n = int(ok.sum())
    if n == 0:
        return {"n": 0}
    p, a = p[ok], a[ok]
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
    syms = [str(s) for s in d["syms"]]
    btc_j = syms.index("BTC")
    t_train = (ts(TRAIN[0]), ts(TRAIN[1]))
    out = {"train_window": TRAIN, "lambda": LAM, "horizons": {}}
    # chain-sum reference numbers (from the backtest) for comparison
    try:
        bt = json.load(open(os.path.join(HERE, "backtest_chains_20261128.json")))
    except FileNotFoundError:
        bt = {"windows": {}}
    for H in HORIZONS:
        grid = d[f"grid_{H}"]
        closes = d[f"close_{H}"]
        vols = d[f"vol_{H}"]
        X, y = build_features(closes, vols, grid, btc_j)
        tr = (grid >= t_train[0]) & (grid <= t_train[1])
        Xtr = X[tr].reshape(-1, 6)
        ytr = y[tr].reshape(-1)
        ok = np.isfinite(Xtr).all(axis=1) & np.isfinite(ytr)
        mu, sd, w, ybar = ridge_fit(Xtr[ok], ytr[ok])
        print(f"--- H={H}m (train rows {int(ok.sum())}, "
              f"weights {np.round(w, 4)}, intercept {ybar:.4f}) ---")
        out["horizons"][str(H)] = {"weights": [round(float(x), 4) for x in w],
                                   "intercept_pp": round(float(ybar), 4),
                                   "train_n": int(ok.sum()), "tests": {}}
        for name, (a, b) in TESTS.items():
            te = (grid >= ts(a)) & (grid <= ts(b))
            Xte = X[te].reshape(-1, 6)
            yte = y[te].reshape(-1)
            okte = np.isfinite(Xte).all(axis=1) & np.isfinite(yte)
            Xs = (Xte[okte] - mu) / sd
            pred = Xs @ w + ybar
            m = metrics(pred, yte[okte])
            out["horizons"][str(H)]["tests"][name] = m
            ref = bt.get("windows", {}).get(name, {}).get("metrics", {}) \
                .get(f"{H}min_SIGNOLS", {})
            print(f"  {name}: n={m['n']} dir {m['direction_pct']}% "
                  f"(cond {m['cond_direction_pct']}%) MAE {m['mae_pp']} "
                  f"vs zero {m['mae_zero_pp']} ({m['mae_vs_zero_pct']:+.1f}%) "
                  f"| chain-sum SIGNOLS dir {ref.get('direction_pct')}% "
                  f"MAE {ref.get('mae_pp')}")
    fn = os.path.join(HERE, "direct_horizons_20261128.json")
    json.dump(out, open(fn, "w"), indent=1)
    print(f"\nwrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
