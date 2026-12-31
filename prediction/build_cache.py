#!/usr/bin/env python3
"""One-time build of the predictor's persistent 1-min cache, then an
incremental API gap-fill to the present minute.

  python3 build_cache.py            # build from backend JSONs + gap-fill
  python3 build_cache.py --gap-only # only the API gap-fill (cache exists)

The cache lives in this folder (cache_1min.npz, uncompressed npz for
fast save/load). The backend data files are never written. Grid runs
2026-05-01 -> now+7d and is extended on later runs.
"""
import os, sys, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pklib as pk


def main():
    gap_only = "--gap-only" in sys.argv
    t0 = time.time()
    if not gap_only or not os.path.exists(pk.CACHE):
        if gap_only:
            print("no cache found; building from backend", flush=True)
        grid, closes, vols, syms = pk.build_cache_from_backend()
        print(f"built from backend JSONs: {time.time()-t0:.1f}s; "
              f"grid {len(grid)} rows ({len(grid)//1440} days), {len(syms)} coins",
              flush=True)
    else:
        grid, closes, vols, syms = pk.load_cache()
        print(f"loaded cache: {time.time()-t0:.1f}s; grid {len(grid)} rows",
              flush=True)
    t0 = time.time()
    grid, closes, vols = pk.extend_grid(grid, closes, vols)
    n, spots = pk.update_cache_from_api(grid, closes, vols, syms)
    print(f"API gap-fill: {time.time()-t0:.1f}s; {n} bars merged", flush=True)
    t0 = time.time()
    pk.save_cache(grid, closes, vols, syms)
    print(f"saved {pk.CACHE}: {time.time()-t0:.1f}s "
          f"({os.path.getsize(pk.CACHE)/1e6:.0f} MB)", flush=True)
    now = int(time.time())
    for j, s in enumerate(syms):
        fin = np.where(np.isfinite(closes[:, j]))[0]
        last = int(grid[fin[-1]]) if len(fin) else None
        age = (now - last) // 60 if last else None
        print(f"  {s}: last bar {age} min ago, spot={spots.get(s)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
