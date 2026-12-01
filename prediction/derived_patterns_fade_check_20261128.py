#!/usr/bin/env python3
"""Follow-up to derived_patterns_20261128.py: is the 1-min/5-min -> 45-min
FADE real, or a shared-endpoint artefact?

The first pass found the last 1-min return negatively predicts the next
45-min return (direction 44.55% pooled, corr -0.040; fading it gives
55.45%). But signal and target share the boundary price p(T): the
signal is the change over [T-60, T) and the target over [T, T+2700),
so a transient displacement of p(T) alone creates a negative
correlation. Two decisive tests:

1. NON-SHARED-ENDPOINT signals: the 1-min and 5-min returns ending 1
   and 5 minutes BEFORE T (no price shared with the target). If the
   fade persists, it is a genuine multi-minute mean reversion; if it
   vanishes, it is the boundary transient.
2. PER-COIN breakdown of the fade (liquid BTC/ETH/SOL/XRP vs sparse
   ASTER/CRO/PEPE/SHIB/VVV/WLFI): if the fade lives only in sparse
   coins, it is a stale-close data artefact, not a market pattern.

Also: the fade at several signal horizons (1, 5, 15 min) vs the 45-min
target, to see how fast it decays; and the calibrated size of a fade
prediction (regression slope) to check the MAE leg.
"""
import json, os
from datetime import datetime, timezone
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
FINAL0 = int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp())
FINAL1 = int(datetime(2026, 11, 11, tzinfo=timezone.utc).timestamp())
FINAL2_END = int(datetime(2026, 11, 29, tzinfo=timezone.utc).timestamp())


def ts(x):
    return datetime.fromtimestamp(int(x), timezone.utc).strftime(
        "%Y-%m-%d %H:%M")


def main():
    d = np.load(os.path.join(HERE, "bars_multi.npz"))
    syms = [str(s) for s in d["syms"]]
    watermark = int(d["watermark_ts"])
    c1 = np.load(os.path.join(HERE, "cache_1min.npz"))
    g1, c1_close = c1["grid"], c1["closes"]
    keep = g1 <= watermark
    g1, c1_close = g1[keep], c1_close[keep]
    assert [str(s) for s in c1["syms"]] == syms

    def close_at(grid_arr, t):
        pos = int(np.searchsorted(grid_arr, t))
        if pos < len(grid_arr) and int(grid_arr[pos]) == t:
            return pos
        return None

    g45, c45 = d["grid_45"], d["close_45"]
    bnd = np.array([T for T in g45 if FINAL0 <= T < FINAL2_END],
                   dtype=np.int64)
    win_of = np.where((bnd >= FINAL0) & (bnd < FINAL1), "FINAL", "FINAL2")
    n_bnd = len(bnd)

    def ret_1min(t_end, minutes_back, gap_min=0):
        """Per-coin log return over the `minutes_back` minutes ending at
        t_end - gap_min*60 (gap_min shifts the window back so it shares
        no price with a target starting at t_end)."""
        te = t_end - 60 * gap_min
        i_end = close_at(g1, te - 60)
        i_start = close_at(g1, te - 60 * (minutes_back + 1))
        if i_end is None or i_start is None:
            return np.full(len(syms), np.nan)
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.log(c1_close[i_end] / c1_close[i_start])

    def target_45(T):
        iT = close_at(g45, T)
        iTp = close_at(g45, T - 2700)
        if iT is None or iTp is None:
            return np.full(len(syms), np.nan)
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.log(c45[iT] / c45[iTp])

    def corr_pair(x, y):
        m = np.isfinite(x) & np.isfinite(y)
        n = int(m.sum())
        if n < 30 or np.std(x[m]) == 0 or np.std(y[m]) == 0:
            return None, n
        return float(np.corrcoef(x[m], y[m])[0, 1]), n

    def dir_acc(pred, actual):
        m = np.isfinite(pred) & np.isfinite(actual)
        n = int(m.sum())
        if n < 30:
            return None, n
        return float((np.sign(pred[m]) == np.sign(actual[m])).mean() * 100), n

    A = np.array([target_45(T) for T in bnd])  # (n_bnd, C)

    out = {"signals": {}, "per_coin": {}, "generated_at_utc":
           datetime.now(timezone.utc).isoformat()}

    # ---- test 1: signal horizon x gap (shared endpoint or not) ----
    for minutes_back in (1, 5, 15):
        for gap in (0, 1, 5):
            S = np.array([ret_1min(T, minutes_back, gap) for T in bnd])
            entry = {}
            for wname, m in (("pooled", np.ones(n_bnd, bool)),
                             ("FINAL", win_of == "FINAL"),
                             ("FINAL2", win_of == "FINAL2")):
                acc, n = dir_acc(S[m].ravel(), A[m].ravel())
                c, nc = corr_pair(S[m].ravel(), A[m].ravel())
                # regression slope of target on signal (the calibrated
                # fade size) and the MAE of the shrunk fade prediction
                mm = np.isfinite(S[m]) & np.isfinite(A[m])
                if mm.sum() > 100:
                    s, a = S[m][mm], A[m][mm]
                    b = float(np.cov(s, a)[0, 1] / np.var(s))
                    pred = -b * s  # fade prediction at the fitted slope
                    mae = float(np.mean(np.abs(pred - a)))
                    mae0 = float(np.mean(np.abs(a)))
                    mae_shrunk = (mae, mae0)
                else:
                    b, mae_shrunk = None, (None, None)
                entry[wname] = {"direction_pct": acc, "n": n, "corr": c,
                                "slope_target_on_signal": b,
                                "fade_mae_pp": None if mae_shrunk[0] is None
                                else mae_shrunk[0] * 100,
                                "mae_zero_pp": None if mae_shrunk[1] is None
                                else mae_shrunk[1] * 100}
            out["signals"][f"last_{minutes_back}min_gap{gap}"] = entry
            print(f"signal last {minutes_back}min, gap {gap}min: pooled dir "
                  f"{entry['pooled']['direction_pct']:.2f}% corr "
                  f"{entry['pooled']['corr']:+.4f} slope "
                  f"{entry['pooled']['slope_target_on_signal']:+.3f} "
                  f"fade-MAE {entry['pooled']['fade_mae_pp']:.4f} vs zero "
                  f"{entry['pooled']['mae_zero_pp']:.4f} "
                  f"(FINAL {entry['FINAL']['direction_pct']:.2f}% / "
                  f"FINAL2 {entry['FINAL2']['direction_pct']:.2f}%)")

    # ---- test 2: per-coin fade (last 1-min, gap 0) and liquid/sparse ----
    S1 = np.array([ret_1min(T, 1, 0) for T in bnd])
    liquid = ["BTC", "ETH", "SOL", "XRP", "DOGE", "LINK", "LTC", "ADA"]
    sparse = ["ASTER", "CRO", "PEPE", "SHIB", "VVV", "WLFI", "BNB", "QNT"]
    per_coin = {}
    for j, s in enumerate(syms):
        acc, n = dir_acc(S1[:, j], A[:, j])
        c, nc = corr_pair(S1[:, j], A[:, j])
        per_coin[s] = {"direction_pct": acc, "n": n, "corr": c}
    out["per_coin"] = per_coin
    for group, names in (("liquid", liquid), ("sparse", sparse)):
        idx = [syms.index(s) for s in names]
        acc, n = dir_acc(S1[:, idx].ravel(), A[:, idx].ravel())
        c, nc = corr_pair(S1[:, idx].ravel(), A[:, idx].ravel())
        print(f"group {group}: dir {acc:.2f}% (n={n:,}) corr {c:+.4f}")
        out[f"group_{group}"] = {"direction_pct": acc, "n": n, "corr": c}
    print("per-coin fade direction (last 1-min -> next 45-min):")
    for s, v in sorted(per_coin.items(),
                       key=lambda kv: (kv[1]["direction_pct"] is None,
                                       kv[1]["direction_pct"] or 0)):
        print(f"  {s:6s} dir {v['direction_pct'] if v['direction_pct'] is None else round(v['direction_pct'], 1)}% "
              f"(n={v['n']:,}) corr {v['corr'] if v['corr'] is None else round(v['corr'], 4)}")

    fn = os.path.join(HERE, "derived_patterns_fade_check_20261128.json")
    with open(fn, "w") as fh:
        json.dump(out, fh, indent=1, default=str)
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
