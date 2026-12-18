#!/usr/bin/env python3
"""Variant B (24h backtest loop) — C1+C4 filter at the derived 60-min
horizon (the 1-hour timeframe, adjusted: derived from 1-min history).

The step-1 C1+C4 filter is the only call rule passing both legs at
1-min (emit only when sign(OLS)==sign(boardR) AND the coin's train
bar-presence >= 0.9; FINAL 54.53% / FINAL2 54.55%). This tests the
same filter at the 1-hour scale: fit the direct 60-min ridge model
(same 6 past-only features as direct_horizons.py, train = October
2026 only), then emit a 60-min call only when the 60-min OLS sign
agrees with the 60-min board return AND the coin's 60-min train
bar-presence is >= 0.9. Score the gated rows on FINAL/FINAL2, both
legs, against the ungated direct-60m model.
"""
import json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import direct_horizons as dh

HERE = os.path.dirname(os.path.abspath(__file__))
H = 60


def main():
    d = np.load(os.path.join(HERE, "bars_multi.npz"))
    syms = [str(s) for s in d["syms"]]
    btc_j = syms.index("BTC")
    grid = d[f"grid_{H}"]
    closes = d[f"close_{H}"]
    vols = d[f"vol_{H}"]
    X, y = dh.build_features(closes, vols, grid, btc_j)
    t_train = (dh.ts(dh.TRAIN[0]), dh.ts(dh.TRAIN[1]))
    tr = (grid >= t_train[0]) & (grid <= t_train[1])
    Xtr = X[tr].reshape(-1, 6)
    ytr = y[tr].reshape(-1)
    ok = np.isfinite(Xtr).all(axis=1) & np.isfinite(ytr)
    mu, sd, w, ybar = dh.ridge_fit(Xtr[ok], ytr[ok])
    # 60-min board return per bar (cross-coin mean, NaN-aware)
    rets = np.full_like(closes, np.nan)
    rets[1:] = (closes[1:] - closes[:-1]) / closes[:-1] * 100.0
    with np.errstate(invalid="ignore"):
        board = np.nanmean(np.where(np.isfinite(rets), rets, np.nan), axis=1)
    # 60-min bar presence per coin over the train window
    presence = np.nanmean(np.isfinite(closes[tr]), axis=0)
    keep = presence >= 0.9
    print(f"train rows {int(ok.sum())}, weights {np.round(w, 4)}, "
          f"intercept {ybar:.4f}; coins with 60m presence>=0.9: "
          f"{int(keep.sum())}/{len(syms)} "
          f"(dropped: {[syms[j] for j in range(len(syms)) if not keep[j]]})")
    out = {"variant": "c1c4-at-60m",
           "method": ("direct 60-min ridge (6 past-only features, train "
                      "October 2026) gated by sign(OLS)==sign(boardR_60m) "
                      "AND train bar-presence>=0.9"),
           "weights": [round(float(x), 4) for x in w],
           "intercept_pp": round(float(ybar), 4),
           "presence_train": {syms[j]: round(float(presence[j]), 4)
                              for j in range(len(syms))},
           "tests": {}}
    for name, (a, b) in dh.TESTS.items():
        te = (grid >= dh.ts(a)) & (grid <= dh.ts(b))
        Xte = X[te].reshape(-1, 6)
        yte = y[te].reshape(-1)
        okte = np.isfinite(Xte).all(axis=1) & np.isfinite(yte)
        Xs = (Xte[okte] - mu) / sd
        pred = Xs @ w + ybar
        # board return and coin index for the gated rows, aligned to okte
        n_te = int(te.sum())
        idx = np.repeat(np.where(te)[0], len(syms))[okte]
        board_te = board[idx]
        coin_idx = np.tile(np.arange(len(syms)), (n_te, 1)).reshape(-1)[okte]
        gate = (np.sign(pred) == np.sign(board_te)) & (presence[coin_idx] >= 0.9)
        m_all = dh.metrics(pred, yte[okte])
        m_gate = dh.metrics(pred[gate], yte[okte][gate]) if gate.any() else {"n": 0}
        print(f"  {name}: ungated n={m_all['n']} dir {m_all['direction_pct']}% "
              f"MAE {m_all['mae_pp']} vs zero {m_all['mae_zero_pp']} | "
              f"gated n={m_gate.get('n')} dir {m_gate.get('direction_pct')}% "
              f"MAE {m_gate.get('mae_pp')} vs zero {m_gate.get('mae_zero_pp')}")
        out["tests"][name] = {"ungated": m_all, "gated_C1C4": m_gate,
                              "gated_n": int(gate.sum())}
    fn = os.path.join(HERE, "test_c1c4_60m_20261128.json")
    json.dump(out, open(fn, "w"), indent=1)
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
