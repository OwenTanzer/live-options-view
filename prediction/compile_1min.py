#!/usr/bin/env python3
"""Compile the 1-minute data into the predictor's persistent cache.

  python3 compile_1min.py              # incremental: API gap + 60-min rewrite
  python3 compile_1min.py --full       # rebuild from backend JSONs (one-time)
  python3 compile_1min.py --backend    # merge backend JSONs (deep-history fills)
  python3 compile_1min.py --no-api     # backend merge only, no API calls

The cache (cache_1min.npz) is the compiled 1-minute store: grid plus
open/high/low/close/volume per coin, float64, append-only. One fetch per
coin serves both the gap fill (bars newer than the cache) and the
authoritative 60-minute rewrite (the last hour's bars, which the
backend may have written while the candles were still forming).
The backend files are the seed and the deep-history authority; the API
is the tail authority. Nothing here touches the predictor or any loop.
"""
import os, sys, time, json
from concurrent.futures import ThreadPoolExecutor
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pklib as pk

REWRITE_MIN = 60


def fetch_ohlc_window(syms, start_ts, end_ts):
    """Parallel OHLC fetch, one window per coin. Returns
    {sym: {ts: (o, h, l, c, v)}} or None for a failed coin."""
    def _one(s):
        try:
            bars = pk.fetch_candles(s, start_ts, end_ts)
        except Exception as e:
            print(f"  {s}: OHLC fetch failed ({e}); keeping cached rows",
                  flush=True)
            return s, None
        return s, {int(b[0]): (float(b[1]), float(b[2]), float(b[3]),
                               float(b[4]), float(b[5])) for b in bars}

    with ThreadPoolExecutor(max_workers=8) as ex:
        return dict(ex.map(_one, syms))


def merge_backend(grid, opens, highs, lows, closes, vols, syms):
    """Merge backend 1-min JSONs into the arrays, append-only: fill only
    rows that are currently NaN. Used for deep-history fills the API
    gap cannot reach. Returns the number of bars merged."""
    n_merged = 0
    for j, s in enumerate(syms):
        with open(os.path.join(pk.DATA_DIR, f"{s}_1min.json")) as f:
            rows = json.load(f)
        t = np.array([r[0] for r in rows], dtype=np.int64)
        # Backend 1-min rows are [time, low, high, open, close, volume]
        # (Coinbase API order, stored un-reordered by the backfill).
        lo = np.array([r[1] for r in rows], dtype=float)
        hi = np.array([r[2] for r in rows], dtype=float)
        o = np.array([r[3] for r in rows], dtype=float)
        c = np.array([r[4] for r in rows], dtype=float)
        v = np.array([r[5] for r in rows], dtype=float)
        order = np.argsort(t)
        t, o, hi, lo, c, v = t[order], o[order], hi[order], lo[order], \
            c[order], v[order]
        pos = np.searchsorted(grid, t)
        ok = (pos < len(grid)) & (grid[np.clip(pos, 0, len(grid) - 1)] == t)
        pos, t = pos[ok], t[ok]
        o, hi, lo, c, v = o[ok], hi[ok], lo[ok], c[ok], v[ok]
        missing = ~np.isfinite(closes[pos, j])
        n = int(missing.sum())
        if n:
            p = pos[missing]
            opens[p, j] = o[missing]
            highs[p, j] = hi[missing]
            lows[p, j] = lo[missing]
            closes[p, j] = c[missing]
            vols[p, j] = v[missing]
            n_merged += n
    return n_merged


def main():
    full = "--full" in sys.argv
    from_backend = "--backend" in sys.argv or "--no-api" in sys.argv
    no_api = "--no-api" in sys.argv
    t_all = time.time()
    timings = {}

    # ---- 1. load (or build) the cache ----
    t0 = time.time()
    if full or not os.path.exists(pk.CACHE):
        if not full:
            print("no cache found; building from backend", flush=True)
        grid, opens, highs, lows, closes, vols, syms = \
            pk.build_cache_from_backend(with_ohlc=True)
        print(f"built from backend JSONs: {time.time()-t0:.1f}s; "
              f"grid {len(grid)} rows, {len(syms)} coins", flush=True)
    else:
        grid, opens, highs, lows, closes, vols, syms = \
            pk.load_cache(with_ohlc=True)
        print(f"loaded cache: {time.time()-t0:.1f}s; grid {len(grid)} rows",
              flush=True)
    timings["load_s"] = round(time.time() - t0, 2)

    # ---- 2. extend the grid ----
    t0 = time.time()
    grid, closes, vols, opens, highs, lows = pk.extend_grid(
        grid, closes, vols, ohlc=(opens, highs, lows))
    timings["extend_s"] = round(time.time() - t0, 2)

    # ---- 3. backend merge (deep fills only) ----
    if from_backend:
        t0 = time.time()
        n = merge_backend(grid, opens, highs, lows, closes, vols, syms)
        timings["backend_merge_s"] = round(time.time() - t0, 2)
        print(f"backend merge: {timings['backend_merge_s']}s; "
              f"{n} bars merged", flush=True)

    # ---- 4. API gap + 60-min rewrite (one parallel fetch) ----
    n_gap = n_rw = 0
    if not no_api:
        t0 = time.time()
        now_min = (int(time.time()) // 60) * 60
        rw_start = now_min - REWRITE_MIN * 60
        fetch_start = rw_start
        for j, s in enumerate(syms):
            fin = np.where(np.isfinite(closes[:, j]))[0]
            last = int(grid[fin[-1]]) if len(fin) else pk.GRID_START
            fetch_start = min(fetch_start, last + 60)
        fetched = fetch_ohlc_window(syms, fetch_start, now_min)
        timings["api_fetch_s"] = round(time.time() - t0, 2)
        t0 = time.time()
        for j, s in enumerate(syms):
            f = fetched.get(s)
            if not f:
                continue
            fin = np.where(np.isfinite(closes[:, j]))[0]
            last = int(grid[fin[-1]]) if len(fin) else pk.GRID_START
            # gap fill (append-only): bars newer than the cache
            for t, (o, hi, lo, c, v) in f.items():
                if t <= last:
                    continue
                pos = int(np.searchsorted(grid, t))
                if pos < len(grid) and grid[pos] == t \
                        and not np.isfinite(closes[pos, j]):
                    opens[pos, j] = o
                    highs[pos, j] = hi
                    lows[pos, j] = lo
                    closes[pos, j] = c
                    vols[pos, j] = v
                    n_gap += 1
            # authoritative rewrite of the last 60 minutes
            lo_i = int(np.searchsorted(grid, rw_start))
            hi_i = int(np.searchsorted(grid, now_min, side="right"))
            for pos in range(lo_i, hi_i):
                t = int(grid[pos])
                if t in f:
                    o, hi, lo, c, v = f[t]
                    if not (np.isfinite(closes[pos, j])
                            and closes[pos, j] == c):
                        n_rw += 1
                    opens[pos, j] = o
                    highs[pos, j] = hi
                    lows[pos, j] = lo
                    closes[pos, j] = c
                    vols[pos, j] = v
                else:
                    if np.isfinite(closes[pos, j]):
                        n_rw += 1
                    opens[pos, j] = np.nan
                    highs[pos, j] = np.nan
                    lows[pos, j] = np.nan
                    closes[pos, j] = np.nan
                    vols[pos, j] = np.nan
        timings["api_merge_s"] = round(time.time() - t0, 2)
        print(f"API gap fill: {n_gap} bars; 60-min rewrite: {n_rw} rows "
              f"changed", flush=True)

    # ---- 5. save ----
    t0 = time.time()
    pk.save_cache(grid, closes, vols, syms, opens=opens, highs=highs,
                  lows=lows)
    timings["save_s"] = round(time.time() - t0, 2)
    total = round(time.time() - t_all, 2)
    print(f"saved {pk.CACHE} ({os.path.getsize(pk.CACHE)/1e6:.0f} MB)")
    print(f"TOTAL compile_1min: {total}s  (timings: {timings})")
    now = int(time.time())
    for j, s in enumerate(syms):
        fin = np.where(np.isfinite(closes[:, j]))[0]
        age = (now - int(grid[fin[-1]])) // 60 if len(fin) else None
        print(f"  {s}: last bar {age} min ago")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
