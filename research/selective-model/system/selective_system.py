#!/usr/bin/env python3
"""Selective prediction system — built to the spec in
~/workspace/research/selective-model-f7-2026-12-10.md, section
"Recommended selective system (spec, not a build)".

Two SEPARATE systems, never combined, never gating each other:

  1. F7 (1-minute): PAT4 ridge (lambda 10), C1+C4 gate, agree + opp +
     top-10-coins + |pred| >= q90 (train-fitted per refit window).
     Silent otherwise (~98.7% of bars). q95 available as a config
     option, not a default.
  2. Fade45 (45-minute): after a >2-sigma down 45m bar (sigma =
     trailing-30d std, 960 bars, min 100), predict up by m, the mean
     next-45m return after down-fires fitted on train only.

Read-only on the predictor and the backend: this module never writes
to the predictor directory, never modifies predict.py or any published
predictor, never touches the backend data files. It builds its own
in-memory grids from held data. No GitHub, no Notion, no email, no
cron, no live trading. Research output only.

Every rule below traces to the study harness
(~/workspace/research/selective-model/selective_combos.py); the
verification runner (run_verify.py) replays the study's folds through
THIS code and compares against the study JSON.
"""
import gc
import json
import os
import sys
import time
from datetime import datetime, timezone

import numpy as np

PREDICTOR = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/predictor"
R3 = "/home/hatch/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/method-refinement-2026-11-28-round3"
BACKEND_1MIN = "/home/hatch/workspace/crypto-backend/data/coinbase"
sys.path.insert(0, PREDICTOR)
sys.path.insert(0, R3)
import pklib as pk          # noqa: E402  (read-only: load_cache, build helpers)
import wf_harness5 as h5    # noqa: E402  (read-only: features, ridge, folds)

HERE = os.path.dirname(os.path.abspath(__file__))
STUDY_JSON = "/home/hatch/workspace/research/selective-model/selective_combos_2026-12-10.json"
BARS_MULTI = os.path.join(PREDICTOR, "bars_multi.npz")

LAM = 10.0
TOP11 = ["ADA", "DOGE", "ETH", "LINK", "LTC", "ONDO", "SOL", "SUI", "TAO", "XLM", "XRP"]
WIN = {1: 43200, 5: 8640, 15: 2880, 30: 1440, 45: 960, 60: 720}  # bars in 30d
MIN_BARS = 100
GRID_START = "2026-05-01T00:00:00Z"
FADE_FIT_START = "2026-05-01T00:00:00Z"  # study: fade m fitted May 1 -> test start

# Study fold windows (from wf_harness5.FOLDS — the CODE's folds, which are
# what the study actually ran; the report's Method table lists different
# train windows and is wrong on this point, see BUILD_REPORT.md).
FOLDS = dict(h5.FOLDS)
FOLDS["SEPT"] = ("2026-08-01T00:00:00Z", "2026-09-01T00:00:00Z",
                 "2026-09-01T00:00:00Z", "2026-10-01T00:00:00Z")
FOLD_ORDER = ["A", "B", "FINAL", "FINAL2", "SEPT"]


def ts(s):
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def iso(t):
    return datetime.fromtimestamp(int(t), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- scoring
def score_rows(pred, act):
    """Direction and MAE vs zero on finite rows (study semantics)."""
    ok = np.isfinite(pred) & np.isfinite(act)
    n = int(ok.sum())
    if n == 0:
        return {"n": 0, "direction_pct": None, "direction_cond_pct": None,
                "mae_pp": None, "zero_mae_pp": None, "mae_vs_zero_pct": None}
    p, a = pred[ok], act[ok]
    direction = float((np.sign(p) == np.sign(a)).mean() * 100.0)
    moving = a != 0
    cond = float((np.sign(p[moving]) == np.sign(a[moving])).mean() * 100.0) \
        if moving.any() else None
    mae = float(np.mean(np.abs(p - a)))
    mae_zero = float(np.mean(np.abs(a)))
    return {"n": n, "direction_pct": round(direction, 2),
            "direction_cond_pct": (None if cond is None else round(cond, 2)),
            "mae_pp": round(mae, 4), "zero_mae_pp": round(mae_zero, 4),
            "mae_vs_zero_pct": round(100.0 * (mae_zero - mae) / mae_zero, 2)
            if mae_zero > 0 else None}


def se_pct(direction, n):
    if direction is None or not n:
        return None
    p = direction / 100.0
    return round(100.0 * float(np.sqrt(p * (1 - p) / n)), 2)


def pooled_direction(cells):
    """Pool direction across cells: sum correct / sum n (not mean of %)."""
    n_tot = sum(c["n"] for c in cells if c.get("n"))
    if not n_tot:
        return {"n": 0, "direction_pct": None, "se_dir_pp": None}
    correct = sum(c["direction_pct"] / 100.0 * c["n"] for c in cells if c.get("n"))
    pct = round(100.0 * correct / n_tot, 2)
    return {"n": n_tot, "direction_pct": pct, "se_dir_pp": se_pct(pct, n_tot)}


# ---------------------------------------------------------------- data
def load_study_cache():
    """The predictor's held 1-min cache (May 1 - Dec 5 grid; closes finite
    through Nov 28). Read-only."""
    return pk.load_cache()


def load_extended_cache(syms, grid_end_ts):
    """Build a fresh 1-min grid from the held backend JSON files, in memory
    ONLY — never writes cache_1min.npz or any backend file. Same layout as
    pk.build_cache_from_backend, restricted to the given symbol list so the
    universe (and symbol order) is identical to the study cache.
    Backend rows are [time, low, high, open, close, volume] (Coinbase
    order); close is r[4], volume r[5]."""
    grid = np.arange(ts(GRID_START), grid_end_ts, 60, dtype=np.int64)
    closes = np.full((len(grid), len(syms)), np.nan)
    vols = np.full((len(grid), len(syms)), np.nan)
    for j, s in enumerate(syms):
        with open(os.path.join(BACKEND_1MIN, f"{s}_1min.json")) as fh:
            rows = json.load(fh)
        t = np.array([r[0] for r in rows], dtype=np.int64)
        c = np.array([r[4] for r in rows], dtype=float)
        v = np.array([r[5] for r in rows], dtype=float)
        order = np.argsort(t)
        t, c, v = t[order], c[order], v[order]
        pos = np.searchsorted(grid, t)
        ok = (pos < len(grid)) & (grid[np.clip(pos, 0, len(grid) - 1)] == t)
        closes[pos[ok], j] = c[ok]
        vols[pos[ok], j] = v[ok]
    return grid, closes, vols, list(syms)


def build_1m_features(grid, closes, vols, syms, slice_from):
    """Slice the grid at slice_from (peak-memory cut: 90d feature warm-up
    only), then build H=1 bars and PAT4 features exactly as the study.
    Returns (g1, features dict, valid1, closes1m)."""
    cut = ts(slice_from)
    m = grid >= cut
    grid, closes, vols = grid[m], closes[m], vols[m]
    gH, closesH, volsH, validH = h5.build_hbars(grid, closes, vols, 1)
    f = h5.compute_features(gH, closesH, volsH, syms, 1, valid=validH)
    keep = gH >= cut
    g1 = gH[keep]
    for k in list(f.keys()):
        f[k] = f[k][keep]
    valid1 = validH[keep]
    closes1m = closesH[keep]
    del closesH, volsH, closes, vols
    gc.collect()
    return g1, f, valid1, closes1m


def rolling_std(r, W, min_bars=MIN_BARS):
    """Trailing-W sample std of returns, past-only (study verbatim)."""
    n, C = r.shape
    rf = np.where(np.isfinite(r), r, 0.0)
    cnt = np.isfinite(r).astype(np.float64)
    cs = np.concatenate([np.zeros((1, C)), np.cumsum(rf, axis=0)], axis=0)
    cs2 = np.concatenate([np.zeros((1, C)), np.cumsum(rf * rf, axis=0)], axis=0)
    cc = np.concatenate([np.zeros((1, C)), np.cumsum(cnt, axis=0)], axis=0)
    lo = np.maximum(0, np.arange(n) - W)
    hi = np.arange(n)
    s = cs[hi] - cs[lo]
    s2 = cs2[hi] - cs2[lo]
    c = cc[hi] - cc[lo]
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = np.where(c > 0, s / np.maximum(c, 1), np.nan)
        var = np.where(c > 1, (s2 - c * mean * mean) / np.maximum(c - 1, 1), np.nan)
    std = np.sqrt(np.where(var > 0, var, np.nan))
    return np.where(c >= min_bars, std, np.nan)


def derive_45m_closes(grid, closes):
    """Derive 45m bar closes from 1-min closes, replicating
    derive_horizons.derive_ohlc's close rule exactly: close of window
    [s, s+2700) = last finite 1-min close inside the window; NaN where
    the window holds no 1-min bar. Bar starts are epoch-anchored
    (45 divides 1440, so midnight-aligned), exactly like bars_multi.
    Returns (starts, closes45)."""
    step = 45 * 60
    t0 = int(grid[0])
    t1 = int(grid[-1]) + 60
    start0 = (t0 // step) * step
    starts = np.arange(start0, t1 - step + 1, step, dtype=np.int64)
    nH, C = len(starts), closes.shape[1]
    Cl = np.full((nH, C), np.nan)
    bidx = ((grid - start0) // step).astype(np.int64)
    nrows = int((bidx < nH).sum())
    if nrows == 0:
        return starts, Cl
    bidx = bidx[:nrows]
    uniq, gstart = np.unique(bidx, return_index=True)
    ar = np.arange(nrows)
    for j in range(C):
        c = closes[:nrows, j]
        has = np.isfinite(c)
        if not has.any():
            continue
        li = np.where(has, ar, -1)
        last = np.maximum.reduceat(li, gstart)
        ok = last >= 0
        Cl[uniq[ok], j] = c[last[ok].astype(int)]
    return starts, Cl


# ---------------------------------------------------------------- F7 (1-minute system)
class F7System:
    """F7 at q90 (q95 as config option): PAT4 ridge, C1+C4 gate, agree +
    opp + top-10 + |pred| >= q. Silent otherwise.

    NOTE on the C1+C4 presence rule: the study's F7 mask does not apply
    the presence drop directly — it applies the top-10 restriction, and
    no top-10 coin is ever presence-dropped (sparse ∩ TOP11 is empty on
    every fold). The presence rule is enforced here for the C1+C4 check
    cell and reported for F7; it is vacuous for F7 itself.
    """

    def __init__(self, q=0.90, lam=LAM):
        assert q in (0.90, 0.95), "only q90 (default) and q95 (option) ship"
        self.q = q
        self.lam = lam
        self.fitted = False

    def fit(self, f, g1, valid1, syms, tr0, tr1):
        """Fit both ridges on the train window; fit q on train predictions;
        fit the affine calibration on train F7 rows (MAE only)."""
        self.syms = list(syms)
        self.C = len(syms)
        self.top11_idx = [syms.index(s) for s in TOP11 if s in syms]
        tr_rows = h5.window_rows(g1, tr0, tr1)
        tr_rows = tr_rows[tr_rows + 1 < len(g1)]
        self.tr_rows = tr_rows

        def fit_predict(feats, target_sign):
            Xtr, ytr, coin_tr, _ = h5.assemble(f, tr_rows, feats)
            oktr = h5.finite_rows(Xtr, ytr)
            Xtr_f, ytr_f = Xtr[oktr], ytr[oktr]
            tgt = np.sign(ytr_f) if target_sign else ytr_f
            m = h5.ridge_fit(Xtr_f, tgt, lam=self.lam)
            pred_tr = h5.ridge_pred(m, Xtr_f)
            return m, pred_tr, ytr_f, coin_tr[oktr], oktr

        self.model_sg, pred_tr_sg, ytr_f, coin_tr_f, oktr = fit_predict(
            h5.FEATS_PAT4, True)
        self.model_ols, pred_tr_ols, _, _, _ = fit_predict(h5.FEATS_PAT4, False)
        fin = np.isfinite(pred_tr_sg)
        self.q_val = float(np.quantile(np.abs(pred_tr_sg[fin]), self.q))
        # presence per coin over train rows -> sparse drop set (C1+C4 rule)
        presence = valid1[tr_rows].mean(axis=0)
        self.presence = {syms[j]: round(float(presence[j]), 4) for j in range(self.C)}
        self.sparse = sorted(syms[j] for j in range(self.C) if presence[j] < 0.9)
        # calibration (affine, train F7 rows) — MAE leg only
        brd_tr = f["boardR"][tr_rows].reshape(-1)[oktr]
        r1_tr = f["r1"][tr_rows].reshape(-1)[oktr]
        sel_tr = (np.isfinite(pred_tr_sg) & np.isfinite(brd_tr) &
                  (np.sign(pred_tr_sg) == np.sign(brd_tr)))
        opp_tr = (np.isfinite(brd_tr) & np.isfinite(r1_tr) & (brd_tr != 0) &
                  (r1_tr != 0) & (np.sign(brd_tr) != np.sign(r1_tr)))
        sel_tr = sel_tr & opp_tr & (np.abs(pred_tr_sg) >= self.q_val)
        f7_tr = sel_tr & np.isin(coin_tr_f, self.top11_idx)
        ok = np.isfinite(pred_tr_sg) & np.isfinite(ytr_f) & f7_tr
        if ok.sum() >= 30:
            A = np.column_stack([np.ones(int(ok.sum())), pred_tr_sg[ok]])
            (a, b), *_ = np.linalg.lstsq(A, ytr_f[ok], rcond=None)
            self.cal = (float(a), float(b))
        else:
            self.cal = (0.0, 1.0)
        self.fitted = True
        return {"q": round(self.q_val, 4), "sparse_coins_dropped": self.sparse,
                "cal": [round(self.cal[0], 4), round(self.cal[1], 4)],
                "train_rows": int(len(tr_rows))}

    def predict(self, f, g1, te_rows):
        """Predict on test rows. Returns flat arrays + masks + target."""
        assert self.fitted
        te_rows = te_rows[te_rows + 1 < len(g1)]
        self.te_rows = te_rows
        Xte, yte, coin_te, _ = h5.assemble(f, te_rows, h5.FEATS_PAT4)
        okte = h5.finite_rows(Xte, yte)
        pred_sg = np.full(len(yte), np.nan)
        pred_sg[okte] = h5.ridge_pred(self.model_sg, Xte[okte])
        pred_ols = np.full(len(yte), np.nan)
        pred_ols[okte] = h5.ridge_pred(self.model_ols, Xte[okte])
        brd = f["boardR"][te_rows].reshape(-1)
        r1 = f["r1"][te_rows].reshape(-1)
        agree = (np.isfinite(pred_sg) & np.isfinite(brd) &
                 (np.sign(pred_sg) == np.sign(brd)))
        opp = (np.isfinite(brd) & np.isfinite(r1) & (brd != 0) & (r1 != 0) &
               (np.sign(brd) != np.sign(r1)))
        top11_te = np.isin(coin_te, self.top11_idx)
        sel_f7 = agree & opp & (np.abs(pred_sg) >= self.q_val) & top11_te
        # C1+C4 check cell (OLS gate + presence drop)
        keep_c4 = ~np.isin(coin_te, [self.syms.index(s) for s in self.sparse])
        agree_ols = (np.isfinite(pred_ols) & np.isfinite(brd) &
                     (np.sign(pred_ols) == np.sign(brd)))
        c1c4 = agree_ols & keep_c4
        self._last = {"pred_sg": pred_sg, "pred_ols": pred_ols, "yte": yte,
                      "coin_te": coin_te, "brd": brd, "r1": r1,
                      "sel_f7": sel_f7, "c1c4": c1c4,
                      "denom": int(np.isfinite(yte).sum())}
        return self._last

    def score(self):
        """Score the last predict() call: F7 cell + C1+C4 check cell."""
        L = self._last
        pred_sg, yte, denom = L["pred_sg"], L["yte"], L["denom"]

        def cell(pred, mask):
            m = np.asarray(mask, dtype=bool) & np.isfinite(pred) & np.isfinite(yte)
            out = score_rows(np.where(m, pred, np.nan), yte)
            out["coverage_pct"] = round(100.0 * int(m.sum()) / denom, 2) if denom else None
            out["se_dir_pp"] = se_pct(out["direction_pct"], out["n"])
            return out

        f7 = cell(pred_sg, L["sel_f7"])
        # calibrated MAE (affine cal fitted on train F7 rows; direction unchanged)
        m = L["sel_f7"] & np.isfinite(pred_sg) & np.isfinite(yte)
        if int(m.sum()) >= 30:
            cp = self.cal[0] + self.cal[1] * pred_sg[m]
            f7["cal_mae"] = {"n": int(m.sum()),
                             "mae_pp": round(float(np.mean(np.abs(cp - yte[m]))), 4),
                             "zero_mae_pp": round(float(np.mean(np.abs(yte[m]))), 4)}
        c1c4 = cell(L["pred_ols"], L["c1c4"])
        # call ledger: the actual calls (coin, bar time, sign, |pred|)
        calls = []
        idx = np.where(L["sel_f7"])[0]
        nte = len(self.te_rows)
        for i in idx:
            row, j = divmod(int(i), self.C)
            calls.append({"coin": self.syms[j],
                          "bar_time_utc": iso(int(self._g1[self.te_rows[row]])),
                          "sign": int(np.sign(pred_sg[i])),
                          "pred_pp": round(float(pred_sg[i]), 4)})
        return {"F7": f7, "C1C4_OLS_check": c1c4,
                "calls": calls, "n_calls": len(calls),
                "calls_per_day": None,  # filled by the runner (needs test days)
                "up_share": (round(float((pred_sg[L['sel_f7']] > 0).mean()), 3)
                             if L["sel_f7"].sum() else None)}

    def set_grid(self, g1):
        self._g1 = g1


# ---------------------------------------------------------------- Fade45 (45-minute system)
class Fade45System:
    """45m down-fade, standalone: >2-sigma down 45m bar -> predict up by m.
    Own horizon only; never mapped onto 1m bars, never merged with F7."""

    def __init__(self, grid45, close45, syms):
        self.grid = np.asarray(grid45)
        self.close = np.asarray(close45, dtype=float)
        self.syms = list(syms)
        self.C = len(syms)
        rets = np.full_like(self.close, np.nan, dtype=float)
        rets[1:] = (self.close[1:] - self.close[:-1]) / self.close[:-1] * 100.0
        self.rets = rets
        self.sig = rolling_std(rets, WIN[45])
        self.down2 = rets < -2.0 * self.sig
        self.y = np.full_like(rets, np.nan)
        self.y[:-1] = rets[1:]
        self.m = None

    @classmethod
    def from_bars_multi(cls, path=BARS_MULTI):
        bm = np.load(path)
        syms = [str(s) for s in bm["syms"]]
        return cls(bm["grid_45"], bm["close_45"], syms)

    @classmethod
    def from_1m(cls, grid1, closes1, vols1, syms):
        """Derive 45m bars from 1-min data with the harness's own
        build_hbars(45): close = last 1-min close at or before the grid
        time. NOTE: build_hbars grid times are window ENDS, so this
        series is end-indexed and its closes sit one minute past the
        window end. Prefer from_1m_closes (derive_ohlc semantics,
        start-indexed, exactly like bars_multi). Kept for diagnostics."""
        gH, closesH, volsH, validH = h5.build_hbars(grid1, closes1, vols1, 45)
        return cls(gH, closesH, syms)

    @classmethod
    def from_1m_closes(cls, grid1, closes1, syms):
        """Derive 45m bars from 1-min closes with derive_ohlc's close
        rule (start-indexed, exactly like bars_multi)."""
        starts, Cl = derive_45m_closes(grid1, closes1)
        return cls(starts, Cl, syms)

    def fit_m(self, start_ts, end_ts):
        """m = mean next-45m return after down-fires in [start, end).
        Past-only by construction (caller passes a train window)."""
        w = (self.grid >= start_ts) & (self.grid < end_ts)
        fires = w[:, None] & self.down2
        vals = self.y[fires]
        vals = vals[np.isfinite(vals)]
        self.m = float(np.nanmean(vals)) if len(vals) else float("nan")
        self.m_n = int(len(vals))
        return {"m_down_pp": round(self.m, 4), "m_n_fires": self.m_n}

    def score(self, te0, te1, m=None):
        """Score fired bars in [te0, te1): pred = m, target = next-bar
        return. Mirrors the study's Hcell exactly."""
        if m is None:
            m = self.m
        assert m is not None and np.isfinite(m), "fit m before scoring"
        te = (self.grid >= te0) & (self.grid < te1)
        pred = np.where(te[:, None] & self.down2, m, np.nan)
        out = score_rows(pred.reshape(-1), self.y.reshape(-1))
        denom = int(np.isfinite(self.y[te]).sum())
        out["coverage_pct"] = (round(100.0 * int(np.isfinite(pred).sum()) / denom, 2)
                               if denom else None)
        out["se_dir_pp"] = se_pct(out["direction_pct"], out["n"])
        out["n_events"] = int((te[:, None] & self.down2).sum())
        out["m_down_pp"] = round(float(m), 4)
        # event ledger: the actual fired bars
        events = []
        rows, cols = np.where(te[:, None] & self.down2)
        for r, j in zip(rows, cols):
            if np.isfinite(self.y[r, j]):
                events.append({"coin": self.syms[j],
                               "bar_time_utc": iso(int(self.grid[r])),
                               "next_return_pp": round(float(self.y[r, j]), 4),
                               "hit": bool(self.y[r, j] > 0)})
        out["events"] = events
        return out


# ---------------------------------------------------------------- runners
def run_f7_fold(f7, f, g1, valid1, syms, fold, q=0.90):
    """Fit + score F7 on one study fold. Returns the F7 cell, C1+C4 check,
    q value, sparse list, call ledger."""
    tr0, tr1, te0, te1 = [ts(s) for s in FOLDS[fold]]
    fit_info = f7.fit(f, g1, valid1, syms, tr0, tr1)
    te_rows = h5.window_rows(g1, te0, te1)
    f7.set_grid(g1)
    f7.predict(f, g1, te_rows)
    sc = f7.score()
    sc["F7"]["test_days"] = round((te1 - te0) / 86400.0, 2)
    sc["F7"]["calls_per_day"] = round(sc["n_calls"] / sc["F7"]["test_days"], 1)
    sc["calls_per_day"] = sc["F7"]["calls_per_day"]
    sc["fold"] = fold
    sc["q_val"] = fit_info["q"]
    sc["sparse_coins_dropped"] = fit_info["sparse_coins_dropped"]
    sc["cal"] = fit_info["cal"]
    return sc


def run_fade45_fold(fade, fold, fit_start=None, fit_end=None):
    """Fit m + score fade45 on one study fold. Study replication uses
    fit window May 1 -> test start; the rolling system uses the train
    window instead (caller passes fit_start/fit_end)."""
    tr0, tr1, te0, te1 = [ts(s) for s in FOLDS[fold]]
    if fit_start is None:
        fit_start = ts(FADE_FIT_START)
    if fit_end is None:
        fit_end = te0
    m_info = fade.fit_m(fit_start, fit_end)
    sc = fade.score(te0, te1)
    sc["fold"] = fold
    sc["test_days"] = round((te1 - te0) / 86400.0, 2)
    sc["calls_per_day"] = round(sc["n"] / sc["test_days"], 1)
    sc["m_fit_window"] = [iso(fit_start), iso(fit_end)]
    sc["m_fit"] = m_info
    return sc


def load_study_data(slice_from="2026-07-01T00:00:00Z", verbose=True):
    """Study-replication data path: held cache -> Jul-1 slice -> features,
    plus bars_multi fade machinery. Returns dict."""
    t0 = time.time()
    grid, closes, vols, syms = load_study_cache()
    if verbose:
        print(f"cache: {len(grid)} rows, {len(syms)} coins, "
              f"last finite close {iso(int(grid[np.where(np.isfinite(closes).any(axis=1))[0][-1]]))}",
              flush=True)
    g1, f, valid1, closes1m = build_1m_features(grid, closes, vols, syms, slice_from)
    if verbose:
        print(f"features: {len(g1)} rows in {time.time()-t0:.0f}s", flush=True)
    fade = Fade45System.from_bars_multi()
    if verbose:
        print(f"fade45 bars: {len(fade.grid)} bars, "
              f"{iso(int(fade.grid[0]))} .. {iso(int(fade.grid[-1]))}", flush=True)
    return {"grid": grid, "closes": closes, "vols": vols, "syms": syms,
            "g1": g1, "f": f, "valid1": valid1, "closes1m": closes1m,
            "fade": fade}
