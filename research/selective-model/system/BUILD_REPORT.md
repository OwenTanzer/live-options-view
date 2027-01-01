# Selective prediction system — build report

**Date:** 2026-12-10. **Spec:** `~/workspace/research/selective-model-f7-2026-12-10.md`,
section "Recommended selective system (spec, not a build)". **Build:** Cian's go-ahead
2026-12-10 13:33 CST. **Local only** — no GitHub, no Notion, no email, no cron,
no paper-loop restart, no live trading. `predict.py` and every published
predictor file untouched; the predictor directory and backend data files were
only read, never written.

## What was built

`~/workspace/research/selective-model/system/`

| File | What it is |
|---|---|
| `config.json` | Parameters, spec traceability, verification targets |
| `selective_system.py` | The system: `F7System`, `Fade45System`, data loaders, feature builder, fold/rolling runners |
| `run_verify.py` | Replays the study folds through the built code, compares to the study JSON |
| `run_dry.py` | Rolling 30-day refit, scored on the latest held backend data, plus "calls now" |
| `verify_2026-12-10.json` | Verification numbers |
| `dry_run_2026-12-10.json` | Dry-run numbers and call ledgers |
| `README.md` | Usage |
| `BUILD_REPORT.md` | This file |

**System 1 — F7 (1-minute):** PAT4 ridge (λ=10), C1+C4 gate, agree + opp +
top-10-coins + |pred| ≥ q90 (train-fitted per refit window). Silent otherwise.
q95 as a config option, not a default. Refit on a rolling 30-day train.

**System 2 — Fade45 (45-minute, separate):** after a >2σ down 45m bar
(σ = trailing-30d std, 960 bars, min 100), predict up by m, the mean next-45m
return after down-fires fitted on train only. Never merged with F7, never
gates it.

**Nothing else ships:** no q98/q99, no 3σ fade, no confirmations, no kitchen
sink, no union, no precedence pool.

## Verification — exact reproduction (PASS)

`run_verify.py` replays all five study folds through the built code.
Every cell reproduces the study to the printed precision — **all deltas 0.00**.

| Fold | F7 q90 built | F7 q90 study | n | Fade45 built | Fade45 study | n |
|---|---|---|---|---|---|---|
| A | 65.13% | 65.13% | 3,416 | 72.92% | 72.92% | 96 |
| B | 64.74% | 64.74% | 4,322 | 62.20% | 62.20% | 164 |
| FINAL | 66.22% | 66.22% | 4,322 | 60.55% | 60.55% | 218 |
| FINAL2 | 63.80% | 63.80% | 7,944 | 63.39% | 63.39% | 489 |
| SEPT | 59.57% | 59.57% | 14,673 | 58.96% | 58.96% | 597 |

**Pooled FINAL+FINAL2 (the required targets):**

| System | Built | Study | n | Delta |
|---|---|---|---|---|
| F7 q90 | **64.65%** | 64.65% | 12,266 | 0.00pp |
| F7 q95 (option) | **65.83%** | 65.83% | 5,740 | 0.00pp |
| Fade45 | **62.51%** | 62.51% | 707 | 0.00pp |

Also exact: q90 per fold (A 0.1367, B 0.1695, FINAL 0.1768, FINAL2 0.1817,
SEPT 0.1626), sparse-coin lists per fold, fade m per fold
(A 0.0771, B 0.0856, FINAL 0.0873, FINAL2 0.0884, SEPT 0.0502), and the
C1+C4 check cell (FINAL 54.53%, FINAL2 54.55%). Coverage matches everywhere
(F7 q90 1.03–1.42% per fold).

### Discrepancy found in the study report (not in the code)

The study report's Method table lists fold train windows that differ from
the folds the harness actually ran (`wf_harness5.FOLDS`): the report says
FINAL trains Sep 21–Oct 21, B trains Sep 21–Oct 21 and tests Oct 21–Nov 1,
FINAL2 trains Oct 21–Nov 11. The code trains FINAL Oct 1–Nov 1, B Oct 1–21
and tests Oct 21–31 (10 days, confirmed by the JSON's `test_days`), FINAL2
Oct 1–Nov 11. The test windows agree. This build follows the **code's**
folds — the exact reproduction above proves those are the windows the study
numbers come from. The report table is wrong on train windows; the findings
are unaffected.

## Dry run — rolling 30-day refit on the latest held data

Train Nov 10–Dec 9, 2026 (30 days). Test Dec 9 00:00Z – Dec 10 18:00Z
(1.75 days). Extended 1-min cache built in memory from the held backend
files (May 1 – Dec 10 18:59Z, 29 coins); the predictor's own cache was not
modified (its closes end Nov 28).

| System | Direction | n | Coverage | Calls/day | SE |
|---|---|---|---|---|---|
| F7 q90 | **56.43%** | 583 | 1.07% | 333.1 | 2.05pp |
| F7 q95 (option) | 56.02% | 191 | 0.35% | 109.1 | 3.59pp |
| Fade45 | 81.25% | 16 | 1.33% | 9.1 | 9.76pp |
| C1+C4 check | 51.77% | 26,029 | 47.91% | — | 0.31pp |

- **F7 q90, 56.43%:** below the study's 64.65% and below the SEPT fold's
  59.57%. Up-share only 32.2% — the model called down two-thirds of the
  time in a recovery window. Calibrated MAE 0.0916 vs zero 0.0931 (+1.6% —
  magnitude barely beats zero, as in the study). Fitted q90 = 0.1694.
  Sparse (presence < 0.9 on train): AAVE, ASTER, CRO, ENA, HBAR, PEPE,
  QNT, SHIB, WLFI.
- **Fade45, 81.25% on n=16, is not 16 independent observations.** Eleven
  of the 13 hits ride one cluster — the Dec 9 18:45Z 45m bar, on which 10
  coins fired at once (9 hit, WLFI missed). The events are really ~4
  clusters: Dec 9 01:30 (ENA), Dec 9 15:45 (BCH, VVV), Dec 9 18:45 (10
  coins), Dec 10 13:30 (VVV, miss) and 16:30 (HYPE, miss). m = 0.1812
  fitted on the train window (n=948 fires) — larger than the study's
  0.05–0.09 because the train window holds the Dec 3–6 crash and rebound;
  direction is unaffected (m > 0 → predict up).
- **C1C4 at 51.77%** in this window is near chance — same degradation the
  flow-features direction found for both verified rules out of sample.

**Read on the dry run:** the fresh window scores F7 at 56.43%, ~8pp below
its study headline. That is consistent with the flow-features finding, not
a refutation by the study's own bar — falsifying F7-as->60% needs **two
consecutive fresh 30-day windows <58%**, and this is a 1.75-day window
(SE 2.05pp). Do not over-read it either way: the honest claim stays
~60–66% depending on regime, with this window at the low end.

### Calls now (Dec 10, 18:00–18:35Z, outcomes unknown)

9 F7 q90 calls: XLM up 18:01; ADA down 18:11; LINK down 18:12; SUI down
18:12; XLM down 18:12; TAO down 18:17; LINK down 18:18; LINK up 18:19;
DOGE down 18:24. Research output only — never a trading signal.

### Data caveats in the dry run

- **Nine coins' 1-min files end before Dec 10 18:00Z** (deep-walk gaps):
  AAVE Dec 1, AVAX Dec 7, CRO Dec 2, HBAR Dec 5, LTC Dec 10 04:56,
  NEAR Dec 10 17:32, QNT Dec 5, SHIB Dec 2, UNI Dec 7. The pipeline
  handles this via presence/finiteness (they drop out of recent rows);
  none of them is a top-10 coin except LTC, whose train-window presence
  is intact.
- **45m derivation cross-check:** the dry run derives 45m closes from the
  extended 1-min grid with `derive_ohlc`'s exact close rule. Against
  `bars_multi` on the 168,438 overlapping bars, only **8 bars differ**
  (>1e-9), max |diff| 0.30 (max rel 0.28%), all dated Nov 28 on
  CRO/TAO/UNI/SHIB/QNT — the last bars before the cache went stale,
  finalized differently in the backend afterwards. Negligible; none is
  inside the Dec 9–10 test window.
- **Withdrawn first dry-run fade figure:** the first dry run derived 45m
  bars with `build_hbars(45)`, whose grid times are window *ends* and
  whose closes sit one minute past the window end. Its fade45 figure
  (100%, n=11) is withdrawn. The corrected derivation above gives
  81.25% (n=16). F7 numbers were identical in both runs and are
  unaffected.

## Falsification conditions (carried from the study, for the built system)

- F7 as a >65% rule is already falsified as a general claim (SEPT 59.57%).
- F7 as a >60% rule is falsified if two consecutive fresh 30-day windows
  score <58%.
- Fade45 is falsified if a fresh 30-day window scores <55% (judge on
  30-day windows only, never 10-day ones — the Nov 11 fragility note:
  one day moved the headline 3.1pp).
- Any future combination must beat F7 alone on both legs of a fresh pair
  of windows, n ≥ 300 in the intersection.

## How to re-run

```bash
cd ~/workspace/research/selective-model/system
python3 run_verify.py   # ~90s, exit 0 iff headline targets reproduce within 0.1pp
python3 run_dry.py      # ~220s (reads ~4.4GB backend JSONs), regenerates dry_run JSON
```

Run attached in the foreground (no `nohup`). Feature computation peaks
~3.4GB. The Jul-1 grid slice (verification) and Aug-1 slice (dry run)
truncate 90-day lookback features only for rows before the train windows;
no test row is affected.
