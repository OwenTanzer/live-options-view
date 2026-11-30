#!/usr/bin/env python3
"""Pattern analysis on the DERIVED multi-horizon bars (5/15/30/45/60-min
OHLCV resampled from the 1-min data), same procedure as the 1-min
pattern work (~/workspace/research/crypto-patterns-full-history-2026-11-24.md).

  python3 derived_patterns_20261128.py

Data: bars_multi.npz (per horizon: grid/open/high/low/close/vol, syms)
and cache_1min.npz (for the 1-min signals in the cross-horizon tests).
The 1-min cache is sliced to <= the derived watermark (2026-11-28
22:33 UTC) so the two series cover the same span. Backend 1-hour
files are NOT used (stale mid-formation closes).

Time semantics (important): a bar with grid time t covers [t, t+H);
its close is the price at t+H. So the return of the bar starting at
t is r[t] = log(close[t]/close[t-H]) = the price change over
[t, t+H], realised at t+H. All signals use bars ending at or before
the decision time; all targets start at or after it. No lookahead.

Outputs: derived_patterns_20261128.json (all numbers) + printed
tables. No predictor weights are refit; no predictor/loop code is
touched.
"""
import json, os
from datetime import datetime, timezone
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
HORIZONS = (5, 15, 30, 45, 60)
FINAL0 = int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp())
FINAL1 = int(datetime(2026, 11, 11, tzinfo=timezone.utc).timestamp())
FINAL2_END = int(datetime(2026, 11, 29, tzinfo=timezone.utc).timestamp())


def ts(x):
    return datetime.fromtimestamp(int(x), timezone.utc).strftime(
        "%Y-%m-%d %H:%M")


def logret(close):
    """log returns of the bar starting at each grid row: r[i] is the
    change over [grid[i], grid[i]+H]; r[0] is NaN (no previous bar)."""
    r = np.full(close.shape, np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        r[1:] = np.log(close[1:] / close[:-1])
    return r


def corr_pair(x, y):
    """Pearson corr on pairwise-finite entries; returns (corr, n)."""
    m = np.isfinite(x) & np.isfinite(y)
    n = int(m.sum())
    if n < 30 or np.std(x[m]) == 0 or np.std(y[m]) == 0:
        return None, n
    return float(np.corrcoef(x[m], y[m])[0, 1]), n


def direction_acc(pred, actual):
    """Plain-sign direction accuracy; returns (acc_pct, n)."""
    m = np.isfinite(pred) & np.isfinite(actual)
    n = int(m.sum())
    if n < 30:
        return None, n
    return float((np.sign(pred[m]) == np.sign(actual[m])).mean() * 100.0), n


def mae_vs_zero(pred, actual):
    m = np.isfinite(pred) & np.isfinite(actual)
    n = int(m.sum())
    if n < 30:
        return None, None, n
    mae = float(np.mean(np.abs(pred[m] - actual[m])))
    zero = float(np.mean(np.abs(actual[m])))
    return mae, zero, n


def window_mask(grid, start, end):
    """True for grid rows whose bar END (grid+H) falls in [start, end).
    For a return r[i] (realised at grid[i]+H) we use grid[i] as the
    index and require grid[i] in [start-H, end-H); equivalently the
    return's realisation time grid[i]+H in [start, end)."""
    return None  # replaced by per-use masks below


def main():
    d = np.load(os.path.join(HERE, "bars_multi.npz"))
    syms = [str(s) for s in d["syms"]]
    btc = syms.index("BTC")
    watermark = int(d["watermark_ts"])
    c1 = np.load(os.path.join(HERE, "cache_1min.npz"))
    g1 = c1["grid"]
    c1_close = c1["closes"]
    # slice the 1-min cache to the derived watermark
    keep1 = g1 <= watermark
    g1, c1_close = g1[keep1], c1_close[keep1]
    print(f"1-min cache sliced to <= watermark {ts(watermark)}: "
          f"{len(g1)} rows, {ts(g1[0])} .. {ts(g1[-1])}")
    syms1 = [str(s) for s in c1["syms"]]
    assert syms1 == syms

    out = {"horizons": {}, "cross_horizon": {}, "zigzag": {},
           "presence": {}, "generated_at_utc":
           datetime.now(timezone.utc).isoformat(),
           "windows": {"FINAL": ["2026-11-01", "2026-11-11"],
                       "FINAL2": ["2026-11-11", "2026-11-29"]}}

    # ---------------- per-horizon analysis ----------------
    for H in HORIZONS:
        grid = d[f"grid_{H}"]
        close = d[f"close_{H}"]
        vol = d[f"vol_{H}"]
        r = logret(close)  # r[i]: change over [grid[i], grid[i]+H]
        n_bars = len(grid)
        # window index for a return realised at grid[i]+H
        real_t = grid + H * 60
        in_final = (real_t >= FINAL0) & (real_t < FINAL1)
        in_final2 = (real_t >= FINAL1) & (real_t < FINAL2_END)

        res = {"n_bars": n_bars, "grid_start": ts(grid[0]),
               "grid_end": ts(grid[-1])}

        # ---- 1a. lag-1 autocorrelation, per coin and pooled ----
        def lag1_stats(mask):
            # pairs (r[i], r[i+1]) with the second return in `mask`
            x = r[:-1][mask[1:]]
            y = r[1:][mask[1:]]
            c, n = corr_pair(x.ravel(), y.ravel())
            # per-coin autocorr, median across coins with n>=100
            per = []
            for j in range(len(syms)):
                cj, nj = corr_pair(x[:, j], y[:, j])
                if cj is not None and nj >= 100:
                    per.append(cj)
            return {"pooled_corr": c, "n_pairs": n,
                    "median_coin_corr":
                    float(np.median(per)) if per else None,
                    "n_coins": len(per),
                    "mean_coin_corr":
                    float(np.mean(per)) if per else None}
        res["lag1_autocorr"] = {
            "all": lag1_stats(np.ones(n_bars, bool)),
            "FINAL": lag1_stats(in_final),
            "FINAL2": lag1_stats(in_final2)}

        # ---- 1b. board autocorrelation ----
        # board[i] = mean return across coins with finite r[i]
        with np.errstate(invalid="ignore"):
            board = np.nanmean(np.where(np.isfinite(r), r, np.nan), axis=1)
        nfin = np.isfinite(r).sum(axis=1)
        board = np.where(nfin >= 10, board, np.nan)
        board_x, board_y = board[:-1], board[1:]
        bc, bn = corr_pair(board_x, board_y)
        bc_f, bn_f = corr_pair(board_x[in_final[1:]], board_y[in_final[1:]])
        bc_f2, bn_f2 = corr_pair(board_x[in_final2[1:]],
                                board_y[in_final2[1:]])
        res["board_autocorr"] = {"all": (bc, bn), "FINAL": (bc_f, bn_f),
                                 "FINAL2": (bc_f2, bn_f2)}
        res["board_return_std_pp"] = {
            "all": float(np.nanstd(board) * 100),
            "FINAL": float(np.nanstd(board[in_final]) * 100),
            "FINAL2": float(np.nanstd(board[in_final2]) * 100)}

        # ---- 1c. BTC contemporaneous vs leading vs board ex-BTC ----
        board_ex = np.nanmean(
            np.where(np.isfinite(r), r, np.nan)[:, [j for j in range(len(syms)) if j != btc]],
            axis=1)
        nfin_ex = np.isfinite(r[:, [j for j in range(len(syms)) if j != btc]]).sum(axis=1)
        board_ex = np.where(nfin_ex >= 10, board_ex, np.nan)
        btc_r = r[:, btc]
        cont, cn = corr_pair(btc_r, board_ex)
        lead, ln = corr_pair(btc_r[:-1], board_ex[1:])
        # BTC lag-1 (own)
        btc_lag, btc_ln = corr_pair(btc_r[:-1], btc_r[1:])
        res["btc_board"] = {
            "contemporaneous_corr": cont, "n": cn,
            "leading_corr_btc_t_vs_board_t+1": lead, "n_lead": ln,
            "btc_own_lag1": btc_lag, "n_btc_lag1": btc_ln}

        # ---- 1d. mean reversion after big moves (past-only) ----
        # after a >2-sigma bar (sigma = trailing 30-day std of r per coin,
        # approximated by the pooled std over the prior 30 days of bars),
        # what is the next bar's mean return and sign-reversal rate?
        sig = np.nanstd(r, axis=0)  # per-coin full-history std (for the cut)
        big = {}
        for side in ("down", "up"):
            if side == "down":
                sel = r[:-1] < -2 * sig[None, :]
            else:
                sel = r[:-1] > 2 * sig[None, :]
            sel = sel & np.isfinite(r[1:])
            nxt = r[1:][sel]
            rev = float((np.sign(nxt) != np.sign(r[:-1][sel])).mean()) \
                if len(nxt) else None
            big[side] = {"n": int(len(nxt)),
                         "mean_next_pp": float(np.nanmean(nxt) * 100)
                         if len(nxt) else None,
                         "reversal_rate_pct": None if rev is None
                         else round(rev * 100, 1)}
        res["after_big_move"] = big

        # ---- 2a. volatility clustering: |r| predicts next |r| ----
        def abs_stats(mask):
            x = np.abs(r[:-1][mask[1:]])
            y = np.abs(r[1:][mask[1:]])
            c, n = corr_pair(x.ravel(), y.ravel())
            per = []
            for j in range(len(syms)):
                cj, nj = corr_pair(x[:, j], y[:, j])
                if cj is not None and nj >= 100:
                    per.append(cj)
            # top vs bottom quartile of |r[t]| -> mean |r[t+1]|
            m = np.isfinite(x) & np.isfinite(y)
            q = np.nanquantile(x[m], [0.25, 0.75]) if m.sum() > 100 else (None, None)
            top = float(np.mean(y[m][x[m] >= q[1]])) if q[1] is not None else None
            bot = float(np.mean(y[m][x[m] <= q[0]])) if q[0] is not None else None
            return {"pooled_corr": c, "n_pairs": n,
                    "median_coin_corr": float(np.median(per)) if per else None,
                    "mean_next_abs_pp_top_quartile": None if top is None else top * 100,
                    "mean_next_abs_pp_bottom_quartile": None if bot is None else bot * 100}
        res["vol_clustering"] = {
            "all": abs_stats(np.ones(n_bars, bool)),
            "FINAL": abs_stats(in_final),
            "FINAL2": abs_stats(in_final2)}

        # ---- 2b. volume -> size and direction of the next bar ----
        # log volume ratio vs trailing 30-bar geometric mean of volume
        with np.errstate(divide="ignore", invalid="ignore"):
            lv = np.where(vol > 0, np.log(vol), np.nan)
        lvr = np.full(lv.shape, np.nan)
        W = 30
        for j in range(len(syms)):
            col = lv[:, j]
            # trailing mean of log-vol over the prior W bars (NaN-aware)
            cs = np.nancumsum(np.where(np.isfinite(col), col, 0.0))
            cn = np.nancumsum(np.isfinite(col).astype(float))
            # mean over [i-W, i)
            idx = np.arange(len(col))
            lo = np.maximum(idx - W, 0)
            s = cs[idx - 1] - np.where(lo > 0, cs[lo - 1], 0.0)
            n_ = cn[idx - 1] - np.where(lo > 0, cn[lo - 1], 0.0)
            with np.errstate(invalid="ignore", divide="ignore"):
                trail = s / n_
            lvr[:, j] = col - trail
        lvr = np.where(np.isfinite(lvr), lvr, np.nan)
        # signal lvr[i] (known at grid[i]+H) vs next bar r[i+1]
        def vol_stats(mask):
            s = lvr[:-1][mask[1:]]
            nxt = r[1:][mask[1:]]
            c_size, n_size = corr_pair(s.ravel(), np.abs(nxt).ravel())
            c_dir, n_dir = corr_pair(s.ravel(), nxt.ravel())
            # tercile means of |next| and of next return by lvr
            m = np.isfinite(s) & np.isfinite(nxt)
            if m.sum() > 300:
                qs = np.nanquantile(s[m], [1/3, 2/3])
                lo_m = s[m] <= qs[0]
                hi_m = s[m] >= qs[1]
                terc = {"mean_next_abs_pp_low_lvr": float(np.mean(np.abs(nxt[m][lo_m]))) * 100,
                        "mean_next_abs_pp_high_lvr": float(np.mean(np.abs(nxt[m][hi_m]))) * 100,
                        "mean_next_pp_low_lvr": float(np.mean(nxt[m][lo_m])) * 100,
                        "mean_next_pp_high_lvr": float(np.mean(nxt[m][hi_m])) * 100}
            else:
                terc = {}
            acc, nacc = direction_acc(s, nxt)
            return {"corr_lvr_vs_next_abs": c_size, "n_size": n_size,
                    "corr_lvr_vs_next_return": c_dir, "n_dir": n_dir,
                    "direction_acc_sign_lvr_vs_sign_next_pct": acc,
                    "n_dir_acc": nacc, **terc}
        res["volume"] = {
            "all": vol_stats(np.ones(n_bars, bool)),
            "FINAL": vol_stats(in_final),
            "FINAL2": vol_stats(in_final2)}

        # ---- 6. bar presence ----
        pres = np.isfinite(close).mean(axis=0)
        res["presence"] = {syms[j]: round(float(pres[j]), 4)
                           for j in range(len(syms))}
        # presence in November only
        nov = (grid >= FINAL0) & (grid < FINAL2_END)
        pres_nov = np.isfinite(close[nov]).mean(axis=0)
        res["presence_nov"] = {syms[j]: round(float(pres_nov[j]), 4)
                               for j in range(len(syms))}
        # first finite close per coin (when the coin's history starts)
        first = {}
        for j in range(len(syms)):
            fin = np.where(np.isfinite(close[:, j]))[0]
            first[syms[j]] = ts(grid[fin[0]]) if len(fin) else None
        res["first_finite_close"] = first
        res["return_std_pp"] = float(np.nanstd(r) * 100)
        res["zero_return_frac_pct"] = float(
            (np.abs(r) < 1e-12).sum() / np.isfinite(r).sum() * 100)

        out["horizons"][f"H{H}"] = res
        print(f"H={H}: lag1 pooled {res['lag1_autocorr']['all']['pooled_corr']} "
              f"(n={res['lag1_autocorr']['all']['n_pairs']}), "
              f"board lag1 {bc}, BTC cont {cont}, BTC lead {lead}")

    # ---------------- cross-horizon tests ----------------
    # Targets are the derived-bar returns R_H(T) = log(close_H[T]/close_H[T-H]),
    # the change over [T, T+H]. Signals are the last 1-min / 5-min returns
    # ENDING at T (past-only).
    def close_at(grid_arr, t):
        pos = int(np.searchsorted(grid_arr, t))
        if pos < len(grid_arr) and int(grid_arr[pos]) == t:
            return pos
        return None

    g45 = d["grid_45"]
    c45 = d["close_45"]

    # Build the 45-min-boundary table once (per coin)
    bnd = []
    for T in g45:
        if T < FINAL0 or T >= FINAL2_END:
            continue
        # target: derived 45-min return over [T, T+2700]
        iT = close_at(g45, T)
        iTprev = close_at(g45, T - 2700)
        if iT is None or iTprev is None:
            continue
        bnd.append(T)
    bnd = np.array(bnd, dtype=np.int64)
    n_bnd = len(bnd)
    print(f"45-min boundaries in Nov: {n_bnd}")

    def sig_1min(T, minutes_back):
        """Per-coin return over the `minutes_back` minutes ending at T
        (1-min cache). The price at T is the close of the 1-min bar
        starting at T-60; the price at T-minutes_back*60 is the close
        of the bar starting at T-60*(minutes_back+1)."""
        i_end = close_at(g1, T - 60)
        i_start = close_at(g1, T - 60 * (minutes_back + 1))
        if i_end is None or i_start is None:
            return np.full(len(syms), np.nan)
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.log(c1_close[i_end] / c1_close[i_start])

    def sig_5min_bar(T):
        """Per-coin last 5-min derived-bar return ending at T."""
        g5 = d["grid_5"]
        c5 = d["close_5"]
        i_end = close_at(g5, T - 300)
        i_start = close_at(g5, T - 600)
        if i_end is None or i_start is None:
            return np.full(len(syms), np.nan)
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.log(c5[i_end] / c5[i_start])

    def target_H(T, H):
        gH = d[f"grid_{H}"]
        cH = d[f"close_{H}"]
        iT = close_at(gH, T)
        iTp = close_at(gH, T - H * 60)
        if iT is None or iTp is None:
            return np.full(len(syms), np.nan)
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.log(cH[iT] / cH[iTp])

    win_of = np.where((bnd >= FINAL0) & (bnd < FINAL1), "FINAL", "FINAL2")

    def run_cross(name, sig_fn, target_Hs):
        """sig_fn(T) -> per-coin signal ending at T; target_Hs: list of H
        to test as targets. Returns per-target pooled + per-window stats."""
        res = {}
        for H in target_Hs:
            S = np.array([sig_fn(T) for T in bnd])  # (n_bnd, C)
            A = np.array([target_H(T, H) for T in bnd])
            entry = {}
            for wname, m in (("pooled", np.ones(n_bnd, bool)),
                             ("FINAL", win_of == "FINAL"),
                             ("FINAL2", win_of == "FINAL2")):
                acc, n = direction_acc(S[m].ravel(), A[m].ravel())
                c, nc = corr_pair(S[m].ravel(), A[m].ravel())
                mae, zero, nm = mae_vs_zero(S[m], A[m])
                entry[wname] = {"direction_pct": acc, "n": n,
                                "corr": c, "n_corr": nc,
                                "mae_pp": None if mae is None else mae * 100,
                                "mae_zero_pp": None if zero is None else zero * 100,
                                "n_mae": nm}
            # board version: mean signal vs mean target per boundary
            with np.errstate(invalid="ignore"):
                Sb = np.nanmean(np.where(np.isfinite(S), S, np.nan), axis=1)
                Ab = np.nanmean(np.where(np.isfinite(A), A, np.nan), axis=1)
            nfb = np.isfinite(S).sum(axis=1)
            nfa = np.isfinite(A).sum(axis=1)
            Sb = np.where(nfb >= 10, Sb, np.nan)
            Ab = np.where(nfa >= 10, Ab, np.nan)
            entry["board"] = {}
            for wname, m in (("pooled", np.ones(n_bnd, bool)),
                             ("FINAL", win_of == "FINAL"),
                             ("FINAL2", win_of == "FINAL2")):
                acc, n = direction_acc(Sb[m], Ab[m])
                c, nc = corr_pair(Sb[m], Ab[m])
                entry["board"][wname] = {"direction_pct": acc, "n": n,
                                         "corr": c, "n_corr": nc}
            res[f"target_{H}m"] = entry
        out["cross_horizon"][name] = res
        return res

    run_cross("last_1min_return_vs_next", lambda T: sig_1min(T, 1), (30, 45, 60))
    run_cross("last_5min_return_1min_vs_next", lambda T: sig_1min(T, 5), (30, 45, 60))
    run_cross("last_5min_derived_bar_vs_next", sig_5min_bar, (30, 45, 60))

    # ---------------- zigzag peak/valley structure ----------------
    # 5% zigzag on the 1-min closes per coin (finite segments only).
    # For each completed leg (amplitude >= 5%), per horizon H: at the
    # first H-bar close where the leg's covered amplitude fraction >= f,
    # did the NEXT H-bar continue in the leg's direction? The fraction
    # is hindsight-defined (the eventual amplitude is only known after
    # the leg ends) — this measures the shape of completed moves, not a
    # tradeable signal.
    def zigzag_legs(prices, times, thresh=0.05):
        """prices: 1-D finite-segment closes; times: matching timestamps.
        Returns list of (t_start, p_start, t_end, p_end, direction)."""
        legs = []
        if len(prices) < 3:
            return legs
        direction = 0  # +1 up-leg, -1 down-leg
        ext_t, ext_p = times[0], prices[0]
        run_high_t, run_high_p = times[0], prices[0]
        run_low_t, run_low_p = times[0], prices[0]
        last_tp_t, last_tp_p = times[0], prices[0]
        for t, p in zip(times[1:], prices[1:]):
            if direction == 0:
                # before the first leg is confirmed, track the running
                # high AND low separately; a leg is confirmed only when
                # the price moves >= thresh from the opposite extreme
                # (a single running extreme that follows the last price
                # would only catch one-minute 5% jumps, not moves that
                # build over hours)
                if p > run_high_p:
                    run_high_t, run_high_p = t, p
                if p < run_low_p:
                    run_low_t, run_low_p = t, p
                if p >= run_low_p * (1 + thresh):
                    direction = 1
                    last_tp_t, last_tp_p = run_low_t, run_low_p
                    ext_t, ext_p = t, p
                elif p <= run_high_p * (1 - thresh):
                    direction = -1
                    last_tp_t, last_tp_p = run_high_t, run_high_p
                    ext_t, ext_p = t, p
                continue
            if direction == 1:
                if p > ext_p:
                    ext_t, ext_p = t, p
                elif p <= ext_p * (1 - thresh):
                    legs.append((last_tp_t, last_tp_p, ext_t, ext_p, 1))
                    last_tp_t, last_tp_p = ext_t, ext_p
                    direction = -1
                    ext_t, ext_p = t, p
            else:
                if p < ext_p:
                    ext_t, ext_p = t, p
                elif p >= ext_p * (1 + thresh):
                    legs.append((last_tp_t, last_tp_p, ext_t, ext_p, -1))
                    last_tp_t, last_tp_p = ext_t, ext_p
                    direction = 1
                    ext_t, ext_p = t, p
        return legs

    all_legs = []
    for j, s in enumerate(syms):
        col = c1_close[:, j]
        fin = np.isfinite(col)
        # split into finite segments (a NaN run breaks the zigzag)
        segs = []
        start = None
        for i in range(len(col) + 1):
            if i < len(col) and fin[i]:
                if start is None:
                    start = i
            else:
                if start is not None:
                    segs.append((start, i))
                    start = None
        for a, b in segs:
            if b - a < 60:
                continue
            legs = zigzag_legs(col[a:b], g1[a:b])
            for (t0, p0, t1, p1, dr) in legs:
                amp = abs(p1 - p0) / p0
                if amp >= 0.05:
                    all_legs.append((s, t0, p0, t1, p1, dr, amp))
    print(f"zigzag legs >=5% (1-min, all coins, May-Nov): {len(all_legs)}")
    out["zigzag"]["n_legs_ge5pct"] = len(all_legs)
    out["zigzag"]["legs_by_coin"] = {}
    from collections import Counter
    out["zigzag"]["legs_by_coin"] = dict(Counter(l[0] for l in all_legs))

    # per horizon: continuation at amplitude fractions
    for H in HORIZONS:
        gH = d[f"grid_{H}"]
        cH = d[f"close_{H}"]
        per_f = {0.25: [], 0.5: [], 0.75: []}
        for (s, t0, p0, t1, p1, dr, amp) in all_legs:
            j = syms.index(s)
            # H-bars with grid time in [t0, t1): their closes are prices
            # at grid+H. We need closes strictly inside the leg and one
            # bar after the fraction point.
            lo = int(np.searchsorted(gH, t0))
            hi = int(np.searchsorted(gH, t1))
            if hi - lo < 2:
                continue
            closes = cH[lo:hi, j]
            times = gH[lo:hi]
            if not np.all(np.isfinite(closes)):
                continue
            frac = (closes - p0) / (p1 - p0)  # 0 at valley, 1 at peak
            for f in per_f:
                hit = np.where(frac >= f)[0]
                if len(hit) == 0:
                    continue
                k = hit[0]
                if k + 1 >= len(closes):
                    continue
                nxt = closes[k + 1] - closes[k]
                per_f[f].append(1 if np.sign(nxt) == dr else 0)
        entry = {}
        for f, vals in per_f.items():
            entry[f"frac_{f}"] = {
                "n": len(vals),
                "continuation_pct": None if len(vals) < 30 else
                round(float(np.mean(vals)) * 100, 1)}
        out["zigzag"][f"H{H}"] = entry
        print(f"zigzag H={H}: " + ", ".join(
            f"f={f}: n={v['n']} cont={v['continuation_pct']}%" for f, v in entry.items()))

    fn = os.path.join(HERE, "derived_patterns_20261128.json")
    with open(fn, "w") as fh:
        json.dump(out, fh, indent=1, default=str)
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
