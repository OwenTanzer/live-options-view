#!/usr/bin/env python3
"""Shared library for the fast predictor (paper-multi/predictor/).

The slow path (round-7 harness + hour_forecast_run.py) re-reads all 9.5M
backend 1-min bars from JSON and recomputes features over the whole
May-Nov grid on every run (~36s cache build + ~21s features + refit).
This library makes the fast path possible:

  * a persistent 1-min cache (grid/closes/vols/syms, float64) in this
    folder, built ONCE from the backend JSON files and thereafter updated
    incrementally by fetching only the gap since the last cached bar
    from the Coinbase Exchange public candles API (no key, same route
    the backend top-up uses). The backend data files are never written.
  * tail-slice feature computation: the PAT4 features at bar k depend
    only on the last ~90 days (rangePos90 is the longest lookback) plus
    EWMA warm-up, so compute_features runs on the last 95 days only
    instead of the whole grid. Verified bit-identical at bar k against
    the full-grid computation (see verify.py).
  * vectorised gap_bars/pres/mins_since_move/last_moved_R at bar k,
    computed from the full cache (exact; the harness's Python loop over
    all rows is skipped by passing valid=None to compute_features).

Nothing here touches the round-1..7 harness folders or any live loop
code. Research only: no loop restarted, no loop code changed, no cron.
"""
import json, os, time, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
WS = "/home/hatch/workspace"
DATA_DIR = os.path.join(WS, "crypto-backend/data/coinbase")
CACHE = os.path.join(HERE, "cache_1min.npz")
WEIGHTS_NPZ = os.path.join(HERE, "weights.npz")
WEIGHTS_JSON = os.path.join(HERE, "weights.json")

EXCLUDE = {"USDT", "USDS", "USD1", "PAXG", "GRAM"}
TOP11 = ["ADA", "DOGE", "ETH", "LINK", "LTC", "ONDO", "SOL", "SUI", "TAO", "XLM", "XRP"]
GRID_START = int(datetime(2026, 5, 1, tzinfo=timezone.utc).timestamp())
TAIL_DAYS = 95            # feature lookback: 90d rangePos90 + 5d margin
API_SLEEP = 0.1           # seconds between public-API requests
REWRITE_MIN = 60  # minutes before bar k taken authoritatively from the live API


def fetch_window(syms, start_ts, end_ts):
    """Fetch one window of 1-min candles per coin from the public API.
    Returns {sym: {ts: (close, vol)}} or None for a coin whose request
    failed (None = skip that coin, do not touch its cached rows).
    A successful response with zero bars means the coin genuinely had no
    trades in the window — that IS authoritative (empty dict).
    Fetches run in parallel (8 workers, I/O-bound); a single window
    fetch for all 29 coins takes ~2-3s instead of ~13s sequential."""
    from concurrent.futures import ThreadPoolExecutor

    def _one(s):
        try:
            bars = fetch_candles(s, start_ts, end_ts)
        except Exception as e:
            print(f"  {s}: window fetch failed ({e}); keeping cached rows",
                  flush=True)
            return s, None
        return s, {int(b[0]): (float(b[4]), float(b[5])) for b in bars}

    with ThreadPoolExecutor(max_workers=8) as ex:
        return dict(ex.map(_one, syms))


def rewrite_window(grid, closes, vols, syms, fetched, start_ts, end_ts):
    """Rewrite cache rows in [start_ts, end_ts] from a fetch_window result.
    API values where the API returned a bar; NaN where it returned none
    (no trades that minute — the backend's vol-0 placeholder bars for
    sparse coins are NOT real candles and must not survive here).
    Coins whose fetch failed (None) are left untouched.
    Returns the number of rows changed."""
    lo = int(np.searchsorted(grid, start_ts))
    hi = int(np.searchsorted(grid, end_ts, side="right"))
    changed = 0
    for j, s in enumerate(syms):
        f = fetched.get(s)
        if f is None:
            continue
        for pos in range(lo, hi):
            t = int(grid[pos])
            if t in f:
                c, v = f[t]
                if not (np.isfinite(closes[pos, j]) and closes[pos, j] == c):
                    closes[pos, j] = c
                    changed += 1
                if not (np.isfinite(vols[pos, j]) and vols[pos, j] == v):
                    vols[pos, j] = v
                    changed += 1
            else:
                if np.isfinite(closes[pos, j]):
                    closes[pos, j] = np.nan
                    changed += 1
                if np.isfinite(vols[pos, j]):
                    vols[pos, j] = np.nan
                    changed += 1
    return changed
API_PAGE_BARS = 300       # Coinbase candles max per request


def ts(s):
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def grid_end_for(now_ts=None):
    """Grid end (exclusive): now rounded up to the next minute, +7 days."""
    if now_ts is None:
        now_ts = int(datetime.now(timezone.utc).timestamp())
    end = ((now_ts // 60) + 1) * 60 + 7 * 24 * 3600
    return end


def universe():
    syms = []
    for fn in sorted(os.listdir(DATA_DIR)):
        if fn.endswith("_1min.json"):
            s = fn[:-10]
            if s not in EXCLUDE:
                syms.append(s)
    syms.sort()
    return syms


def build_cache_from_backend(grid_end=None, with_ohlc=False):
    """One-time build: read all backend 1-min JSON files into the cache.
    Returns (grid, closes, vols, syms); with with_ohlc=True also the
    opens/highs/lows, as (grid, opens, highs, lows, closes, vols, syms).
    ~36s measured 2026-11-28 (closes/vols only; OHLC adds a little)."""
    syms = universe()
    if grid_end is None:
        grid_end = grid_end_for()
    grid = np.arange(GRID_START, grid_end, 60, dtype=np.int64)
    closes = np.full((len(grid), len(syms)), np.nan)
    vols = np.full((len(grid), len(syms)), np.nan)
    opens = highs = lows = None
    if with_ohlc:
        opens = np.full((len(grid), len(syms)), np.nan)
        highs = np.full((len(grid), len(syms)), np.nan)
        lows = np.full((len(grid), len(syms)), np.nan)
    for j, s in enumerate(syms):
        with open(os.path.join(DATA_DIR, f"{s}_1min.json")) as f:
            rows = json.load(f)
        t = np.array([r[0] for r in rows], dtype=np.int64)
        c = np.array([r[4] for r in rows], dtype=float)
        v = np.array([r[5] for r in rows], dtype=float)
        if with_ohlc:
            # Backend 1-min rows are in COINBASE API ORDER:
            # [time, low, high, open, close, volume] — stored un-reordered
            # by the backfill (see backfill.py). NOT [t, o, h, l, c, v].
            lo = np.array([r[1] for r in rows], dtype=float)
            hi = np.array([r[2] for r in rows], dtype=float)
            o = np.array([r[3] for r in rows], dtype=float)
        order = np.argsort(t)
        t, c, v = t[order], c[order], v[order]
        if with_ohlc:
            o, hi, lo = o[order], hi[order], lo[order]
        pos = np.searchsorted(grid, t)
        ok = (pos < len(grid)) & (grid[np.clip(pos, 0, len(grid) - 1)] == t)
        closes[pos[ok], j] = c[ok]
        vols[pos[ok], j] = v[ok]
        if with_ohlc:
            opens[pos[ok], j] = o[ok]
            highs[pos[ok], j] = hi[ok]
            lows[pos[ok], j] = lo[ok]
    if with_ohlc:
        return grid, opens, highs, lows, closes, vols, syms
    return grid, closes, vols, syms


def _pad_ohlc_to_grid(arr, n_rows):
    """Pad (or truncate) a stored OHLC array to the grid length with NaN,
    so a cache whose grid was extended still saves consistently."""
    if arr is None:
        return None
    if len(arr) == n_rows:
        return arr
    out = np.full((n_rows, arr.shape[1]), np.nan)
    m = min(n_rows, len(arr))
    out[:m] = arr[:m]
    return out


def save_cache(grid, closes, vols, syms, path=None, opens=None, highs=None,
               lows=None):
    """Uncompressed npz: fast save (~1-2s) and fast load, ~142MB.
    Opens/highs/lows are stored when given; when they are NOT given,
    any already stored in the file are PRESERVED (padded to the grid
    with NaN if the grid grew) — so callers that only know closes/vols
    (predict.py, build_cache.py) can never wipe the OHLC columns."""
    path = path or CACHE
    if opens is None or highs is None or lows is None:
        try:
            z = np.load(path)
            if opens is None and "opens" in z:
                opens = _pad_ohlc_to_grid(z["opens"], len(grid))
            if highs is None and "highs" in z:
                highs = _pad_ohlc_to_grid(z["highs"], len(grid))
            if lows is None and "lows" in z:
                lows = _pad_ohlc_to_grid(z["lows"], len(grid))
        except Exception:
            pass
    kw = dict(grid=grid, closes=closes, vols=vols, syms=np.array(syms))
    if opens is not None:
        kw["opens"] = _pad_ohlc_to_grid(opens, len(grid))
    if highs is not None:
        kw["highs"] = _pad_ohlc_to_grid(highs, len(grid))
    if lows is not None:
        kw["lows"] = _pad_ohlc_to_grid(lows, len(grid))
    np.savez(path, **kw)


def load_cache(path=None, with_ohlc=False):
    """Returns (grid, closes, vols, syms); with with_ohlc=True returns
    (grid, opens, highs, lows, closes, vols, syms), with NaN arrays
    where the file holds no OHLC columns yet."""
    z = np.load(path or CACHE)
    grid, closes, vols = z["grid"], z["closes"], z["vols"]
    syms = list(z["syms"])
    if not with_ohlc:
        return grid, closes, vols, syms
    n, C = closes.shape
    opens = z["opens"] if "opens" in z else np.full((n, C), np.nan)
    highs = z["highs"] if "highs" in z else np.full((n, C), np.nan)
    lows = z["lows"] if "lows" in z else np.full((n, C), np.nan)
    return grid, opens, highs, lows, closes, vols, syms


def extend_grid(grid, closes, vols, now_ts=None, ohlc=None):
    """Extend the cache grid to now+7d if needed; returns new arrays.
    With ohlc=(opens, highs, lows) the OHLC arrays are extended the
    same way and returned as well (6-tuple); otherwise the usual
    3-tuple."""
    end = grid_end_for(now_ts)
    if end <= grid[-1] + 60:
        return (grid, closes, vols) if ohlc is None else \
            (grid, closes, vols, ohlc[0], ohlc[1], ohlc[2])
    new_grid = np.arange(grid[0], end, 60, dtype=np.int64)
    n_new, C = len(new_grid), closes.shape[1]
    new_closes = np.full((n_new, C), np.nan)
    new_vols = np.full((n_new, C), np.nan)
    new_closes[:len(grid)] = closes
    new_vols[:len(grid)] = vols
    if ohlc is None:
        return new_grid, new_closes, new_vols
    new_o, new_h, new_l = (np.full((n_new, C), np.nan) for _ in range(3))
    for new_arr, old_arr in zip((new_o, new_h, new_l), ohlc):
        new_arr[:len(grid)] = old_arr
    return new_grid, new_closes, new_vols, new_o, new_h, new_l


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_candles(symbol, start_ts, end_ts):
    """1-min candles for symbol over [start_ts, end_ts), paged at 300 bars.
    Returns list of backend-format bars [t, o, h, l, c, v]."""
    bars = []
    cur = start_ts
    while cur < end_ts:
        page_end = min(cur + API_PAGE_BARS * 60, end_ts)
        url = ("https://api.exchange.coinbase.com/products/"
               f"{symbol}-USD/candles?granularity=60"
               f"&start={datetime.fromtimestamp(cur, timezone.utc).isoformat()}"
               f"&end={datetime.fromtimestamp(page_end, timezone.utc).isoformat()}")
        try:
            data = http_json(url)
        except urllib.error.HTTPError as e:
            print(f"  {symbol}: candles HTTP {e.code} for {cur}..{page_end} — skipped")
            cur = page_end
            time.sleep(API_SLEEP)
            continue
        for b in data:
            bars.append([b[0], b[3], b[2], b[1], b[4], b[5]])
        cur = page_end
        time.sleep(API_SLEEP)
    bars.sort(key=lambda r: r[0])
    return bars


def fetch_spot(symbol):
    try:
        tk = http_json(f"https://api.exchange.coinbase.com/products/{symbol}-USD/ticker")
        time.sleep(API_SLEEP)
        return float(tk.get("price")) if tk.get("price") else None
    except Exception:
        return None


def update_cache_from_api(grid, closes, vols, syms, now_ts=None, verbose=True,
                          fetch_spots=True, opens=None, highs=None, lows=None):
    """Fetch only the gap since each coin's last cached bar and merge.
    Appends into the arrays in place; returns (n_bars_merged, spots dict).
    Old bars are never overwritten (append-only, same as the backend).
    With opens/highs/lows given, the OHLC columns are filled in the same
    append-only pass (fetch_candles already returns full OHLCV bars).
    NOTE: this fills MISSING bars only. Bars the backend wrote while a
    candle was still forming (vol-0 placeholders, slightly-off closes)
    survive it — the authoritative 60-min rewrite in rewrite_window()
    is what corrects those; predict.py runs both, gap-fill first."""
    if now_ts is None:
        now_ts = int(datetime.now(timezone.utc).timestamp())
    now_min = (now_ts // 60) * 60
    n_merged = 0
    spots = {}
    for j, s in enumerate(syms):
        col = closes[:, j]
        fin = np.where(np.isfinite(col))[0]
        last = int(grid[fin[-1]]) if len(fin) else GRID_START
        start = last + 60
        if start >= now_min:
            if fetch_spots:
                spots[s] = fetch_spot(s)
            continue
        bars = fetch_candles(s, start, now_min)
        for b in bars:
            t, o, hi, lo, c, v = b
            pos = int(np.searchsorted(grid, t))
            if pos < len(grid) and grid[pos] == t and not np.isfinite(closes[pos, j]):
                closes[pos, j] = c
                vols[pos, j] = v
                if opens is not None:
                    opens[pos, j] = o
                if highs is not None:
                    highs[pos, j] = hi
                if lows is not None:
                    lows[pos, j] = lo
                n_merged += 1
        if fetch_spots:
            spots[s] = fetch_spot(s)
    if verbose:
        print(f"merged {n_merged} fresh API bars into the cache", flush=True)
    return n_merged, spots


def choose_bar_k(gH, validH, syms, now_ts):
    """Same rule as hour_forecast_run.py: latest grid minute <= now with
    BTC valid, maximising the valid-coin count over the last 15 minutes."""
    btc = syms.index("BTC")
    now_row = int(np.searchsorted(gH, now_ts, side="right")) - 1
    best_k, best_cnt = None, -1
    for kk in range(max(0, now_row - 15), now_row + 1):
        if not validH[kk, btc]:
            continue
        cnt = int(validH[kk].sum())
        if cnt >= best_cnt:  # >= : ties keep the LATER minute
            best_k, best_cnt = kk, cnt
    return int(best_k), int(best_cnt)


def vectorised_gap(valid):
    """Exact gap_bars (consecutive invalid bars ending at each row) and
    pres, vectorised. Bit-identical to the harness's Python loop
    (verified: max abs diff 0.0 on the 95-day tail)."""
    n, C = valid.shape
    ar = np.arange(n)
    iv = np.where(valid, ar[:, None], -1)
    lastv = np.maximum.accumulate(iv, axis=0)
    gap = np.where(valid, 0, ar[:, None] - lastv).astype(np.float32)
    pres = valid.astype(np.float32)
    return pres, gap


def closesH1(closes):
    """H=1 closesH exactly as build_hbars builds it: forward-filled closes,
    sampled at the grid minute itself, NaN where the coin has no bar that
    minute, cast to float32. (For H=1, build_hbars' valid is exactly
    'close finite at that row', and the sampled ffill is the row's own
    ffilled close.)"""
    import pandas as pd
    cf = pd.DataFrame(closes).ffill().values
    out = np.where(np.isfinite(closes), cf, np.nan)
    return out.astype(np.float32)


def sparsity_at_k(closes, k):
    """Exact pres / gap_bars / mins_since_move / last_moved_R at row k,
    computed from the FULL grid (cheap column scans). Overrides the
    tail-slice values at bar k, so a sparse coin whose last moved bar
    predates the slice is still exact. Matches compute_features'
    definitions (H=1): gap_bars = consecutive invalid bars ending at k;
    mins_since_move = log1p(k - last_moved_row), 9999 if never moved;
    last_moved_R = return at the last moved bar, 0 if never moved.
    R is built from the float32 ffilled closesH (exactly as the harness
    does) — NOT from the raw float64 closes, which differs by ~3e-06pp
    and would corrupt last_moved_R."""
    closesH = closesH1(closes)
    valid_full = np.isfinite(closesH)
    with np.errstate(divide="ignore", invalid="ignore"):
        logc = np.log(closesH.astype(np.float64))
    R_full = np.diff(logc, axis=0,
                     prepend=np.full((1, closes.shape[1]), np.nan)) * 100.0
    R_full = R_full.astype(np.float32)
    n, C = R_full.shape
    ar = np.arange(n)
    # last valid row <= k per coin
    iv = np.where(valid_full[:k + 1], ar[:k + 1, None], -1)
    lastv = iv.max(axis=0)
    gap_bars = np.where(valid_full[k], 0, k - lastv).astype(np.float32)
    pres = valid_full[k].astype(np.float32)
    # last moved row <= k per coin
    moved = np.isfinite(R_full) & (R_full != 0)
    im = np.where(moved[:k + 1], ar[:k + 1, None], -1)
    last_m = im.max(axis=0)
    gap_m = np.where(last_m >= 0, k - last_m, 9999)
    mins_since_move = np.log1p(gap_m.astype(np.float64)).astype(np.float32)
    li = np.clip(last_m, 0, n - 1)
    last_moved_R = np.where(
        last_m >= 0, R_full[li, np.arange(C)], 0.0).astype(np.float32)
    return {"pres": pres, "gap_bars": gap_bars,
            "mins_since_move": mins_since_move, "last_moved_R": last_moved_R}


def sparsity_at_ks(closes, ks):
    """Batched sparsity_at_k: exact pres / gap_bars / mins_since_move /
    last_moved_R for MANY rows ks at once. The full-grid ffill and R are
    built ONCE (the single-call version rebuilds them per call, ~2.3s
    each — 60 calls would cost ~2 minutes); per (coin, k) the last
    valid/moved row is found by searchsorted on precomputed index arrays,
    which is exactly the max-over-prefix the single version computes.
    Returns {name: (len(ks), C) float32 array}. Verified against
    sparsity_at_k per k in verify.py check 4 (max diff 0.0)."""
    closesH = closesH1(closes)
    valid_full = np.isfinite(closesH)
    with np.errstate(divide="ignore", invalid="ignore"):
        logc = np.log(closesH.astype(np.float64))
    R_full = np.diff(logc, axis=0,
                     prepend=np.full((1, closes.shape[1]), np.nan)) * 100.0
    R_full = R_full.astype(np.float32)
    n, C = R_full.shape
    ks = np.asarray(ks, dtype=np.int64)
    B = len(ks)
    moved = np.isfinite(R_full) & (R_full != 0)
    pres = np.empty((B, C), dtype=np.float32)
    gap_bars = np.empty((B, C), dtype=np.float32)
    mins_since_move = np.empty((B, C), dtype=np.float32)
    last_moved_R = np.empty((B, C), dtype=np.float32)
    for j in range(C):
        vidx = np.where(valid_full[:, j])[0]
        midx = np.where(moved[:, j])[0]
        pv = np.searchsorted(vidx, ks, side="right") - 1
        lastv = np.where(pv >= 0, vidx[np.clip(pv, 0, None)], -1)
        pres[:, j] = valid_full[ks, j].astype(np.float32)
        gap_bars[:, j] = np.where(valid_full[ks, j], 0, ks - lastv).astype(np.float32)
        pm = np.searchsorted(midx, ks, side="right") - 1
        last_m = np.where(pm >= 0, midx[np.clip(pm, 0, None)], -1)
        gap_m = np.where(last_m >= 0, ks - last_m, 9999)
        mins_since_move[:, j] = np.log1p(gap_m.astype(np.float64)).astype(np.float32)
        li = np.clip(last_m, 0, n - 1)
        last_moved_R[:, j] = np.where(
            last_m >= 0, R_full[li, j], 0.0).astype(np.float32)
    return {"pres": pres, "gap_bars": gap_bars,
            "mins_since_move": mins_since_move, "last_moved_R": last_moved_R}


def merge_fetched_gap(grid, closes, vols, syms, fetched):
    """Merge a fetch_window result into the cache APPEND-ONLY: fill only
    rows that are currently NaN, never overwrite an existing bar (same
    semantics as update_cache_from_api). Coins whose fetch failed (None)
    are skipped. Returns the number of bars merged. Used by batch mode
    so one parallel fetch serves both the gap fill and (via
    rewrite_window on the same fetched dict) the authoritative rewrite."""
    n_merged = 0
    for j, s in enumerate(syms):
        f = fetched.get(s)
        if not f:
            continue
        for t, (c, v) in f.items():
            pos = int(np.searchsorted(grid, t))
            if pos < len(grid) and grid[pos] == t:
                if not np.isfinite(closes[pos, j]):
                    closes[pos, j] = c
                    vols[pos, j] = v
                    n_merged += 1
    return n_merged
