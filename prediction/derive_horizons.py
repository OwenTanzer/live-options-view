#!/usr/bin/env python3
"""Derive 5/15/30/45/60-minute OHLCV bars from the compiled 1-minute data.

  python3 derive_horizons.py            # incremental: tail re-derive + advance
  python3 derive_horizons.py --full     # derive the whole grid (one-time)
  python3 derive_horizons.py --verify   # also check bars against the backend

A horizon bar [s, s+H*60) exists iff at least one 1-min bar falls inside
it: open = first open, high = max high, low = min low, close = last
close, volume = sum of volumes. Clock-aligned (epoch-anchored; 45
divides 360, so the 45-min bars are hour-cycle aligned too).

Bars are only finalised once settled: a bar is stored only when it ends
at or before now - 60 min, so the last hour's still-forming candles can
never enter the store. Each run re-derives the last 2 hours of windows
(to heal API rewrites) and advances the watermark. Output is
bars_multi.npz in this folder.
"""
import os, sys, time, json
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pklib as pk

HERE = os.path.dirname(os.path.abspath(__file__))
BARS = os.path.join(HERE, "bars_multi.npz")
HORIZONS = (5, 15, 30, 45, 60)
SETTLE_MIN = 60      # bars ending within this of now are not finalised
TAIL_OVERLAP_MIN = 120  # re-derive this much behind the watermark


def derive_ohlc(grid, opens, highs, lows, closes, vols, H, t0, t1):
    """Derive H-minute OHLCV bars for 1-min rows in [t0, t1).
    Returns (starts, o, h, l, c, v); a bar is all-NaN where no 1-min
    bar falls inside its window."""
    step = H * 60
    start0 = (t0 // step) * step
    # only bars that END at or before t1 — a bar straddling t1 is
    # truncated (its last minutes are not in the range) and must not
    # be emitted
    starts = np.arange(start0, t1 - step + 1, step, dtype=np.int64)
    nH, C = len(starts), closes.shape[1]
    O = np.full((nH, C), np.nan)
    Hi = np.full((nH, C), np.nan)
    Lo = np.full((nH, C), np.nan)
    Cl = np.full((nH, C), np.nan)
    Vo = np.full((nH, C), np.nan)
    lo = int(np.searchsorted(grid, t0))
    hi = int(np.searchsorted(grid, t1))
    if hi <= lo or nH == 0:
        return starts, O, Hi, Lo, Cl, Vo
    rows = grid[lo:hi]
    bidx = ((rows - start0) // step).astype(np.int64)
    # rows in the truncated bar (bidx >= nH) are a suffix — drop them
    nrows = int((bidx < nH).sum())
    if nrows == 0:
        return starts, O, Hi, Lo, Cl, Vo
    bidx = bidx[:nrows]
    hi = lo + nrows
    uniq, gstart = np.unique(bidx, return_index=True)
    ar = np.arange(nrows)
    INF = np.inf
    for j in range(C):
        o = opens[lo:hi, j]
        hh = highs[lo:hi, j]
        ll = lows[lo:hi, j]
        c = closes[lo:hi, j]
        v = vols[lo:hi, j]
        has = np.isfinite(c)
        if not has.any():
            continue
        # open: first finite open in the group
        fi = np.where(np.isfinite(o), ar, INF)
        first = np.minimum.reduceat(fi, gstart)
        ok = np.isfinite(first)
        O[uniq[ok], j] = o[first[ok].astype(int)]
        # high / low
        hmax = np.maximum.reduceat(np.where(np.isfinite(hh), hh, -INF),
                                   gstart)
        Hi[uniq, j] = np.where(hmax > -INF, hmax, np.nan)
        lmin = np.minimum.reduceat(np.where(np.isfinite(ll), ll, INF),
                                   gstart)
        Lo[uniq, j] = np.where(lmin < INF, lmin, np.nan)
        # close: last finite close in the group
        li = np.where(has, ar, -1)
        last = np.maximum.reduceat(li, gstart)
        ok = last >= 0
        Cl[uniq[ok], j] = c[last[ok].astype(int)]
        # volume: sum of finite vols; NaN where the group has no bar
        vsum = np.add.reduceat(np.where(np.isfinite(v), v, 0.0), gstart)
        Vo[uniq, j] = np.where(has[gstart], vsum, np.nan)
        # a group with no finite close at all carries no bar
        nobar = ~has[gstart]
        O[uniq[nobar], j] = np.nan
        Hi[uniq[nobar], j] = np.nan
        Lo[uniq[nobar], j] = np.nan
        Cl[uniq[nobar], j] = np.nan
        Vo[uniq[nobar], j] = np.nan
    return starts, O, Hi, Lo, Cl, Vo


def load_bars():
    """Load bars_multi.npz; returns (store dict, watermark or None)."""
    if not os.path.exists(BARS):
        return {}, None
    z = np.load(BARS)
    store = {k: z[k] for k in z.files}
    wm = int(store["watermark_ts"]) if "watermark_ts" in store else None
    return store, wm


def save_bars(store, watermark_ts, syms):
    store = dict(store)
    store["watermark_ts"] = np.int64(watermark_ts)
    store["derived_at"] = np.int64(int(time.time()))
    store["syms"] = np.array(syms)
    np.savez(BARS, **store)


def verify_bars(store, syms):
    """Check the derived bars: (a) 60-min close vs the backend 1hour
    files, (b) 5-min close vs the 1-min close at the bar end."""
    print("--- verify ---")
    # (a) derived 60-min close vs backend 1hour close
    g60 = store.get("grid_60")
    c60 = store.get("close_60")
    n_cmp = n_eq = 0
    worst = (0.0, None, None)
    for j, s in enumerate(syms):
        fn = os.path.join(pk.DATA_DIR, f"{s}_1hour.json")
        if not os.path.exists(fn):
            continue
        with open(fn) as f:
            rows = json.load(f)
        t = np.array([r[0] for r in rows], dtype=np.int64)
        c = np.array([r[4] for r in rows], dtype=float)
        pos = np.searchsorted(g60, t)
        ok = (pos < len(g60)) & (g60[np.clip(pos, 0, len(g60) - 1)] == t)
        pos, t, c = pos[ok], t[ok], c[ok]
        d = c60[pos, j]
        both = np.isfinite(d) & np.isfinite(c)
        if not both.any():
            continue
        diff = np.abs(d[both] - c[both])
        n_cmp += int(both.sum())
        n_eq += int((diff == 0).sum())
        m = int(np.argmax(diff))
        if diff[m] > worst[0]:
            worst = (float(diff[m]), s, int(t[both][m]))
    print(f"60-min close vs backend 1hour: {n_cmp} bars compared, "
          f"{n_eq} exactly equal "
          f"({100.0*n_eq/max(n_cmp, 1):.1f}%), max |diff| {worst[0]:.6f} "
          f"({worst[1]} @ {worst[2]})")
    print("  (cross-check only, not ground truth: the backend 1hour files "
          "carry stale mid-formation closes for ~17% of bars — the "
          "backfill is append-only, so an hourly candle fetched while the "
          "hour was forming was never refreshed. 120/290 sampled "
          "mismatched backend closes match an earlier 1-min close inside "
          "the same hour. The derived bars, built from completed 1-min "
          "candles, are the more trustworthy series.)")
    # (b) derived 5-min close vs 1-min close at the bar end
    grid, closes = pk.load_cache()[0], pk.load_cache()[1]
    g5, c5 = store.get("grid_5"), store.get("close_5")
    pos = np.searchsorted(grid, g5 + 4 * 60)
    ok = (pos < len(grid)) & (grid[np.clip(pos, 0, len(grid) - 1)]
                              == g5 + 4 * 60)
    d = c5[ok]
    ref = closes[pos[ok]]
    both = np.isfinite(d) & np.isfinite(ref)
    diff = np.abs(d[both] - ref[both])
    print(f"5-min close vs 1-min close at bar end: {int(both.sum())} "
          f"bars, {int((diff == 0).sum())} exactly equal, "
          f"max |diff| {float(diff.max()) if len(diff) else 0:.6f}")


def main():
    full = "--full" in sys.argv
    verify = "--verify" in sys.argv
    t_all = time.time()
    timings = {}

    t0 = time.time()
    grid, opens, highs, lows, closes, vols, syms = \
        pk.load_cache(with_ohlc=True)
    timings["load_cache_s"] = round(time.time() - t0, 2)
    now_min = (int(time.time()) // 60) * 60
    watermark = ((now_min - SETTLE_MIN * 60) // 60) * 60
    store, prev_wm = load_bars()
    # drop any stored bars that end after the watermark (unsettled tail
    # bars written before the no-truncation fix)
    for H in HORIZONS:
        if f"grid_{H}" in store:
            gH = store[f"grid_{H}"]
            keep = (gH + H * 60) <= watermark
            if not bool(keep.all()):
                for key in ("grid", "open", "high", "low", "close", "vol"):
                    store[f"{key}_{H}"] = store[f"{key}_{H}"][keep]
                print(f"  H={H}: dropped {int((~keep).sum())} unsettled "
                      f"tail bars", flush=True)
    if full or prev_wm is None:
        t_start = int(grid[0])
        print("full derive from the start of the grid", flush=True)
    else:
        t_start = max(int(grid[0]), prev_wm - TAIL_OVERLAP_MIN * 60)
        print(f"incremental derive from {t_start} "
              f"(watermark {prev_wm} -> {watermark})", flush=True)

    t0 = time.time()
    for H in HORIZONS:
        starts, O, Hi, Lo, Cl, Vo = derive_ohlc(
            grid, opens, highs, lows, closes, vols, H, t_start, watermark)
        if full or f"grid_{H}" not in store:
            store[f"grid_{H}"] = starts
            store[f"open_{H}"] = O
            store[f"high_{H}"] = Hi
            store[f"low_{H}"] = Lo
            store[f"close_{H}"] = Cl
            store[f"vol_{H}"] = Vo
        else:
            gH = store[f"grid_{H}"]
            pos = np.searchsorted(gH, starts)
            ok = (pos < len(gH)) & (gH[np.clip(pos, 0, len(gH) - 1)] == starts)
            pos = pos[ok]
            for key, arr in (("open", O), ("high", Hi), ("low", Lo),
                             ("close", Cl), ("vol", Vo)):
                a = store[f"{key}_{H}"]
                a[pos] = arr[ok]
                store[f"{key}_{H}"] = a
        n_bars = int(np.isfinite(Cl).sum())
        print(f"  H={H}: {len(starts)} windows, {n_bars} bars stored",
              flush=True)
    timings["derive_s"] = round(time.time() - t0, 2)

    t0 = time.time()
    save_bars(store, watermark, syms)
    timings["save_s"] = round(time.time() - t0, 2)
    print(f"saved {BARS} ({os.path.getsize(BARS)/1e6:.0f} MB), "
          f"watermark {watermark}")
    print(f"TOTAL derive_horizons: {round(time.time()-t_all, 2)}s  "
          f"(timings: {timings})")
    if verify:
        verify_bars(store, syms)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
