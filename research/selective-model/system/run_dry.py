#!/usr/bin/env python3
"""Dry-run runner: refit the built selective system on a rolling 30-day
train (Nov 10 - Dec 9, 2026) and score it on the latest held backend data
(Dec 9 - Dec 10 18:00Z), then report what it would call NOW on the
latest held bars.

Research output only — never a trading signal. No predictor files
touched, no backend files written, no GitHub/Notion/email/cron.

  python3 run_dry.py

Writes dry_run_2026-12-10.json next to this script.
"""
import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import selective_system as ss  # noqa: E402
import wf_harness5 as h5  # noqa: E402

OUT = os.path.join(HERE, "dry_run_2026-12-10.json")
GRID_END = ss.ts("2026-12-10T19:00:00Z")
TRAIN = ("2026-11-10T00:00:00Z", "2026-12-09T00:00:00Z")
TEST = ("2026-12-09T00:00:00Z", "2026-12-10T18:00:00Z")
SLICE_FROM = "2026-08-01T00:00:00Z"  # 95d feature warm-up before Nov 10


def per_coin_counts(calls):
    out = {}
    for c in calls:
        out[c["coin"]] = out.get(c["coin"], 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def main():
    t0 = time.time()
    # ---- extended 1-min cache from held backend files (in-memory only) ----
    grid0, closes0, vols0, syms0 = ss.load_study_cache()
    syms = list(syms0)
    grid, closes, vols, syms = ss.load_extended_cache(syms, GRID_END)
    assert syms == syms0, "universe mismatch vs study cache"
    print(f"extended cache: {len(grid)} rows, {len(syms)} coins, "
          f"{ss.iso(int(grid[0]))} .. {ss.iso(int(grid[-1]))}", flush=True)
    last_bar = {}
    for j, s in enumerate(syms):
        fin = np.where(np.isfinite(closes[:, j]))[0]
        last_bar[s] = ss.iso(int(grid[fin[-1]])) if len(fin) else None
    stale = {s: t for s, t in last_bar.items() if t < "2026-12-10T18:00:00Z"}
    print(f"coins whose 1-min file ends before Dec 10 18:00Z: {stale}", flush=True)

    # ---- features (Aug-1 slice: 95d warm-up before the Nov 10 train) ----
    g1, f, valid1, closes1m = ss.build_1m_features(grid, closes, vols, syms, SLICE_FROM)
    print(f"features: {len(g1)} rows in {time.time()-t0:.0f}s", flush=True)

    tr0, tr1 = ss.ts(TRAIN[0]), ss.ts(TRAIN[1])
    te0, te1 = ss.ts(TEST[0]), ss.ts(TEST[1])
    test_days = round((te1 - te0) / 86400.0, 2)

    # ---- F7: fit on rolling 30d train, score on Dec 9-10 ----
    f7_90 = ss.F7System(q=0.90)
    fit90 = f7_90.fit(f, g1, valid1, syms, tr0, tr1)
    f7_95 = ss.F7System(q=0.95)
    fit95 = f7_95.fit(f, g1, valid1, syms, tr0, tr1)
    te_rows = h5.window_rows(g1, te0, te1)
    f7_90.set_grid(g1)
    r90 = f7_90.predict(f, g1, te_rows)
    s90 = f7_90.score()
    f7_95.set_grid(g1)
    f7_95.predict(f, g1, te_rows)
    s95 = f7_95.score()
    for sc in (s90, s95):
        sc["F7"]["test_days"] = test_days
        sc["F7"]["calls_per_day"] = round(sc["n_calls"] / test_days, 1)
    print(f"F7 q90 dry: {s90['F7']['direction_pct']}% n={s90['F7']['n']} "
          f"cov={s90['F7']['coverage_pct']}% calls/day={s90['F7']['calls_per_day']} "
          f"q={fit90['q']} sparse={fit90['sparse_coins_dropped']}", flush=True)
    print(f"F7 q95 dry: {s95['F7']['direction_pct']}% n={s95['F7']['n']} "
          f"cov={s95['F7']['coverage_pct']}% calls/day={s95['F7']['calls_per_day']} "
          f"q={fit95['q']}", flush=True)

    # ---- F7 "calls now": predict-only pass on the latest held bars ----
    now_rows = h5.window_rows(g1, ss.ts("2026-12-10T18:00:00Z"), ss.ts("2026-12-10T18:36:00Z"))
    now_rows = now_rows[now_rows + 1 < len(g1)]
    f7_90.predict(f, g1, now_rows)
    L = f7_90._last
    now_calls = []
    for i in np.where(L["sel_f7"])[0]:
        row, j = divmod(int(i), f7_90.C)
        now_calls.append({"coin": syms[j],
                          "bar_time_utc": ss.iso(int(g1[now_rows[row]])),
                          "sign": int(np.sign(L["pred_sg"][i])),
                          "pred_pp": round(float(L["pred_sg"][i]), 4)})
    print(f"F7 calls now (18:00-18:35Z Dec 10, outcomes unknown): {len(now_calls)}",
          flush=True)

    # ---- Fade45: derive 45m bars from the extended 1-min closes ----
    # (derive_ohlc close rule, start-indexed, exactly like bars_multi)
    fade_derived = ss.Fade45System.from_1m_closes(grid, closes, syms)
    # cross-check derived closes vs bars_multi on the overlap
    bm = np.load(ss.BARS_MULTI)
    gh_bm, cl_bm = bm["grid_45"], bm["close_45"]
    pos = np.searchsorted(fade_derived.grid, gh_bm)
    ok = (pos < len(fade_derived.grid)) & (fade_derived.grid[np.clip(pos, 0, len(fade_derived.grid) - 1)] == gh_bm)
    d_close = fade_derived.close[pos[ok]]
    b_close = cl_bm[ok]
    both = np.isfinite(d_close) & np.isfinite(b_close)
    max_abs = float(np.max(np.abs(d_close[both] - b_close[both]))) if both.any() else None
    max_rel = float(np.max(np.abs(d_close[both] - b_close[both]) / b_close[both])) if both.any() else None
    print(f"derived 45m bars: {len(fade_derived.grid)} bars; vs bars_multi "
          f"overlap max |diff| {max_abs} ({max_rel:.2e} rel)", flush=True)
    # fit m on the rolling 30d train (spec), score on Dec 9-10
    m_info = fade_derived.fit_m(tr0, tr1)
    fsc = fade_derived.score(te0, te1)
    fsc["test_days"] = test_days
    fsc["calls_per_day"] = round(fsc["n"] / test_days, 1)
    print(f"fade45 dry: {fsc['direction_pct']}% n={fsc['n']} "
          f"cov={fsc['coverage_pct']}% calls/day={fsc['calls_per_day']} "
          f"m={m_info['m_down_pp']} (n={m_info['m_n_fires']})", flush=True)
    # latest completed fired 45m bars (the "calls now" view for fade45)
    latest_fires = fsc["events"][-5:] if fsc.get("events") else []
    print(f"latest fade45 fires: {latest_fires}", flush=True)

    out = {"mode": "dry_run_rolling_30d",
           "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "data": {"grid": [ss.iso(int(grid[0])), ss.iso(int(grid[-1]))],
                    "universe_29": syms,
                    "last_1min_bar_per_coin": last_bar,
                    "stale_coins_before_dec10_18z": stale},
           "train_window": list(TRAIN), "test_window": list(TEST),
           "F7_q90": {"fit": fit90, "score": s90["F7"],
                      "C1C4_check": s90["C1C4_OLS_check"],
                      "up_share": s90["up_share"],
                      "calls_per_coin": per_coin_counts(s90["calls"]),
                      "calls": s90["calls"]},
           "F7_q95_option": {"fit": fit95, "score": s95["F7"],
                             "up_share": s95["up_share"],
                             "calls_per_coin": per_coin_counts(s95["calls"]),
                             "calls": s95["calls"]},
           "F7_calls_now_18z_1835z": {"n": len(now_calls), "calls": now_calls,
                                      "note": "outcomes not yet known"},
           "fade45": {"m_fit_window": list(TRAIN), "m_fit": m_info,
                      "score": {k: v for k, v in fsc.items() if k != "events"},
                      "events": fsc["events"],
                      "latest_fires": latest_fires},
           "derive_45m_check": {"overlap_max_abs_diff": max_abs,
                                "overlap_max_rel_diff": max_rel,
                                "n_overlap_bars": int(ok.sum())},
           "elapsed_s": round(time.time() - t0, 1)}
    json.dump(out, open(OUT, "w"), indent=1)
    print(f"wrote {OUT} in {out['elapsed_s']}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
