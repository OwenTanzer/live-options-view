# Selective prediction system

Built 2026-12-10 to the spec in
`~/workspace/research/selective-model-f7-2026-12-10.md`, section
"Recommended selective system (spec, not a build)". Cian's go-ahead:
2026-12-10 13:33 CST. **Local build only.**

## The two systems (separate, never combined, never gating each other)

1. **F7 (1-minute)** — PAT4 ridge (λ=10), C1+C4 gate, agree + opp +
   top-10-coins + |pred| ≥ q90 (train-fitted per refit). Silent
   otherwise (~98.7% of bars). q95 is a config option, not a default.
   Refit the ridge and re-fit q on a rolling 30-day train; re-score on
   a rolling test window. Direction reported WITH coverage every window.
2. **Fade45 (45-minute)** — after a >2σ down 45m bar (σ = trailing-30d
   std, 960 bars, min 100), predict up by m, the mean next-45m return
   after down-fires fitted on train only. ~10–28 calls/day.

Nothing else from the study ships: no q98/q99, no 3σ fade, no
confirmations, no kitchen sink, no union, no precedence pool.

## Files

- `config.json` — parameters, spec traceability, verification targets.
- `selective_system.py` — the system: `F7System`, `Fade45System`,
  data loaders, feature builder, fold/rolling runners. Imports
  `pklib` and `wf_harness5` from the predictor directory **read-only**;
  never writes there, never modifies `predict.py` or any published
  predictor, never writes backend data files.
- `run_verify.py` — replays the study folds (A/B/FINAL/FINAL2/SEPT)
  through the built code and compares against the study JSON.
- `run_dry.py` — rolling 30-day refit (train Nov 10–Dec 9) scored on
  the latest held backend data (Dec 9–Dec 10 18:00Z), plus "calls now".
- `verify_2026-12-10.json` — verification numbers.
- `dry_run_2026-12-10.json` — dry-run numbers and call ledgers.
- `BUILD_REPORT.md` — verification report (numbers vs study, dry-run
  counts, deviations, caveats).

## Use

```bash
cd ~/workspace/research/selective-model/system
python3 run_verify.py            # ~90s, exit 0 iff headline targets reproduce
python3 run_dry.py               # ~3-4 min (reads backend JSONs), dry run
```

Run attached in the foreground (no `nohup` — orphaned background
children get reaped by the runtime). Feature computation peaks ~3.4GB.

## Verified numbers (2026-12-10)

- F7 q90 pooled FINAL+FINAL2: **64.65%** (n=12,266), coverage 1.3% —
  exact reproduction of the study (delta 0.00pp on every fold).
- Fade45 pooled FINAL+FINAL2: **62.51%** (n=707) — exact reproduction.
- F7 q95 pooled FINAL+FINAL2: 65.83% (n=5,740) — exact reproduction.
- C1+C4 check cell reproduces 54.53%/54.55% exactly on FINAL/FINAL2.

See `BUILD_REPORT.md` for the full table, the dry run, and the caveats
(including the report's Method table listing wrong fold train windows —
the code's folds are what ran — and the stale 1-min files for eight
coins in the dry run).
