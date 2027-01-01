# Selective model — findings (direction 4 of 5)

**Date:** 2026-12-10
**Task:** build the model that speaks rarely and is right often, from the verified pieces (step-1 C1+C4 gate, down-fade at 5/15/45m, selective F7), testing combinations on held-out windows.
**Code:** `~/workspace/research/selective-model/selective_combos.py`
**Results:** `~/workspace/research/selective-model/selective_combos_2026-12-10.json`
**Status:** complete. No GitHub push, no Notion writes, no emails. Local only.

## Headline answer

- **The best selective system is F7 alone, at q90.** Pooled across the two published held-out windows (FINAL + FINAL2): **64.65% direction, n = 12,266, coverage 1.3%** of 1-minute bars (~430–470 calls/day across 29 coins). Pooled across all five folds tested: **62.56%, n = 34,677**.
- **Nothing tested stacks on top of F7.** Every combination — F7 ∩ fade, F7 at higher thresholds, fade confirmations, kitchen-sink fade, the precedence system — either does not help or actively hurts, on all five folds. The combinations are reported below as refutations, not hidden.
- **The accuracy ceiling for a selective 1-minute direction model is ~60–66%, not 90%.** The highest reliable pooled number in this study is F7 at q95, 65.83% (FINAL+FINAL2, n = 5,740, 0.6% coverage). On the longest, most reliable window (September, 30 days, n = 14,673) F7 scores 59.57%. No rule, threshold, or combination tested here gets past ~66–69% on any window, and the September fold shows the Oct/Nov numbers flatter the rules.
- **The "no call" default is the system.** F7 at q90 stays silent on ~98.7% of 1-minute bars. That is the design, not a defect: the model earns its accuracy by refusing to speak.

## Method

Walk-forward only, five folds. Train/test windows (UTC):

| fold | train | test | test days |
|------|-------|------|-----------|
| A | 2026-09-21 – 2026-10-11 | 2026-10-11 – 2026-10-21 | 10 |
| B | 2026-10-01 – 2026-10-21 | 2026-10-21 – 2026-10-31 | 10 |
| FINAL | 2026-10-01 – 2026-11-01 | 2026-11-01 – 2026-11-11 | 10 |
| FINAL2 | 2026-10-01 – 2026-11-11 | 2026-11-11 – 2026-11-28 | 17 |
| SEPT | 2026-08-01 – 2026-09-01 | 2026-09-01 – 2026-10-01 | 30 |

*Correction 2026-12-10: the B, FINAL and FINAL2 train windows above are the ones `wf_harness5.FOLDS` actually ran. The first version of this table listed different train windows (B 2026-09-21–10-21, FINAL 2026-09-21–10-21, FINAL2 2026-10-21–11-11) and B's test ending 2026-11-01. The numbers in this report are unaffected — the verification replay reproduces them exactly from the code's folds.*

SEPT is new in this study (the published work used only A/B/FINAL/FINAL2). It is the longest test window and the most statistically reliable fold — and the one where every rule scores lowest. That is a finding, not a footnote.

Rules, all fitted on train only (past-only throughout):

- **C1+C4 gate:** emit the OLS (PAT4 ridge, λ=10) call only when sign(OLS) == sign(boardR) and train bar-presence ≥ 0.9. Drops AAVE, ASTER, BCH, BNB, CRO, PEPE, SHIB, VVV, WLFI in every fold.
- **F7:** C1+C4 gate + agreement + opposition + top-10-coins restriction + |predicted return| ≥ q90 of the train distribution. q95/q98/q99 variants use higher thresholds.
- **Down-fade:** after a >2σ down bar (σ = trailing-30d std of the coin's own returns, bar-count window, past-only), predict up by m, the mean next-bar return after down-fires fitted on train. Tested at 1/5/15/45m as state mapped onto 1m bars, and at own horizons 5/15/45m. 3σ variant, 15m-confirmation, board-agreement, liquid-only, F7-coins-only, and kitchen-sink (down + 15m-confirm + board-agree) variants all tested.
- **Calibration:** an affine calibration (slope/intercept fitted on train) is applied to F7 predictions for MAE scoring only; direction uses the sign, which calibration preserves (slope > 0 in every fold).

Direction is reported with coverage (n / all finite target rows) and standard error. MAE is reported raw and calibrated, always against the zero baseline. A cell passes only if it beats chance on **both** legs (both test windows of a pair) — the same bar the earlier work used.

## Replication check — the harness reproduces the published numbers

| rule | published FINAL / FINAL2 | this study FINAL / FINAL2 |
|------|--------------------------|---------------------------|
| C1+C4 OLS | 54.53% / 54.55% | **54.53% / 54.55% — exact** |
| F7 q90 | 66.25% / 63.85% | 66.22% / 63.80% (Δ 0.03 / 0.05pp) |
| fade 5m down | 55.42% / 51.58% | 56.67% / 51.66% |
| fade 15m down | 54.93% / 53.78% | 54.56% / 53.78% (FINAL2 exact) |
| fade 45m down | 63.67% / 62.98% | 60.55% / 63.39% |

The F7 gaps (0.03–0.05pp) come from the 1m grid being sliced at Jul 1 in this study (peak-memory cut — the full-grid feature computation was OOM-killed twice under load; see § Reproducibility), which truncates the 90-day lookback features for the earliest train rows. Negligible.

The fade-45 FINAL gap (60.55% vs 63.67%) is **a one-day window boundary, not a code difference**. The published fade test window ends Nov 11 23:59:59; the step-1 fold window used here ends Nov 11 00:00. Re-running the original fade script verbatim (`verify_fade_original.py`, a copy of `test_fade_fix_longtrain.py`) reproduces the published numbers exactly (45m 63.67% / 62.98%, 5m 55.42% / 51.58%, 15m 54.93% / 53.78%), and my fade code is bit-identical to it (same `rolling_std`, same WIN, same MIN_BARS = 100). Direct measurement: Nov 11 alone contributed 27 fade-45 events at **88.89%** correct; Nov 1–Nov 11 00:00 scores 60.55% (n = 218), and adding Nov 11 gives 63.67% (n = 245). **The 45m fade's headline FINAL accuracy moves 3.1pp on a single day's 27 events.** That fragility is part of the rule's character at these n, and it is why the pooled numbers below matter more than any single fold.

## The accuracy–coverage frontier (1-minute target)

Pooled direction, FINAL+FINAL2 / all five folds:

| system | FINAL+FINAL2 | all 5 folds | coverage |
|--------|-------------|-------------|----------|
| C1+C4 OLS (gate only) | 54.54% (n=396,454) | 53.67% (n=1,109,024) | 40–52% |
| base selective (agree+opp+top10, no \|pred\| cut) | 61.92% (n=31,582) | 59.74% (n=91,256) | 2.6–3.9% |
| **F7 q90** | **64.65% (n=12,266)** | **62.56% (n=34,677)** | **1.0–1.4%** |
| F7 q95 | 65.83% (n=5,740) | 63.35% (n=14,490) | 0.3–0.6% |
| F7 q98 | 65.69% (n=1,953) | 62.45% (n=4,165) | 0.07–0.23% |
| F7 q99 | 66.99% (n=821) | 62.89% (n=1,617) | 0.02–0.1% |

Per-fold F7 q90: A 65.13% (n=3,416, SE 0.82), B 64.74% (n=4,322, SE 0.73), FINAL 66.22% (n=4,322, SE 0.72), FINAL2 63.80% (n=7,944, SE 0.54), SEPT 59.57% (n=14,673, SE 0.41).

Three things the frontier says:

1. **The magnitude threshold does real work.** Going from base-selective (no |pred| cut) to F7 q90 buys +2.7pp pooled (61.92% → 64.65%) at roughly one-third the coverage. Selectivity is not cosmetic; the |pred| cut is the single most valuable ingredient after the gate itself.
2. **The ladder saturates at q95 and then stops.** q95 over q90: +1.18pp pooled (FINAL+FINAL2) at half the coverage — a small, real gain, but it does not replicate cleanly per fold (A +1.95pp, B +0.19pp, FINAL +2.24pp, FINAL2 +0.87pp, SEPT +0.07pp). q98 over q95: −0.14pp pooled, and **worse than q90 on fold B (59.3% vs 64.74%) and on SEPT (58.51% vs 59.57%)**. q99 is noise (n = 68–611, SE up to 5.67pp). There is no threshold that buys accuracy past ~66–69%; the curve flattens and then the estimates drown in their own standard errors.
3. **F7 is roughly sign-balanced.** Share of up-calls: A 40.7%, B 57.4%, FINAL 53.9%, FINAL2 45.8%, SEPT 45.4%. It is not a one-sided rule. (q99's pooled FINAL+FINAL2 figure, 66.99%, looks like the best number in the table — it is not: q99 collapses to 52.8% on fold B, n = 214, and scores 59.92% on SEPT. It fails the both-legs bar and is noise-dominated at n = 68–611 per fold.)

## Combinations tested — what didn't work

Every combination below was scored on all five folds. "Refuted" means it fails to beat the better parent rule on both legs, or degrades it consistently.

### F7 ∩ fade — REFUTED (hurts on all five folds)

| cell | FINAL | FINAL2 | A | B | SEPT |
|------|-------|--------|---|---|------|
| F7 alone | 66.22% | 63.80% | 65.13% | 64.74% | 59.57% |
| F7 ∩ fade45 | 62.12% (n=132) | 58.33% (n=288) | 50.00% (n=42) | 55.14% (n=107) | 56.04% (n=414) |
| F7 ∩ fade-any | 62.10% (n=314) | 62.04% (n=685) | 58.21% (n=134) | 54.33% (n=289) | 57.15% (n=1,216) |
| F7 ∩ fade45, agree-up | 65.33% (n=75) | 53.37% (n=163) | 63.64% (n=22) | 53.62% (n=69) | 55.96% (n=327) |

Requiring fade confirmation degrades F7 by 2–10pp on every fold. The two signals are nearly disjoint in time (overlap: 13–139 bars per fold out of thousands of F7 calls), so the intersection selects a small, worse subpopulation — F7 calls that coincide with sharp down moves are the ones the ridge model gets wrong most often. **Do not gate F7 on fade. The Nov 29 board-agree/multi-confirm fade results do not transfer to F7.**

### Gating the gate on 1m fade — REFUTED

C1+C4 ∩ fade-1m: 49.43% (FINAL), 50.22% (FINAL2), 46.53% (A), 47.29% (B), 51.10% (SEPT) — worse than C1+C4 alone (54.53/54.55/53.42/54.83/52.40%) on all five folds. The 1m fade state destroys the gate.

### Fade state as a 1-minute timing signal — REFUTED

Mapping fade state at 5/15/45m onto the next 1m bar: fade-state-5 → 46.4–49.96% direction on all folds; fade-state-15 → 45.7–47.8%; fade-state-45 → 48.8–53.0%. All at or below chance. The 1m own-fade (fade1m_down) is 50.9–52.9% — the hairline edge the Nov 29 1m-fade test already found (52.19%/51.42%), not a usable signal. **Fade is an own-horizon phenomenon only; it does not time the next minute.**

### 3σ fade — NO RELIABLE GAIN

| | FINAL | FINAL2 | SEPT | pooled FINAL+FINAL2 |
|---|---|---|---|---|
| fade45 2σ | 60.55% (n=218) | 63.39% (n=489) | 58.96% (n=597) | 62.51% (n=707) |
| fade45 3σ | 67.05% (n=88) | 62.80% (n=207) | 58.33% (n=168) | 64.07% (n=295) |
| fade15 3σ | 59.69% (n=196) | 50.46% (n=434) | 56.45% (n=535) | — |
| fade5 3σ | 58.17% (n=502) | 55.15% (n=1,271) | 56.03% (n=1,715) | — |

3σ helps at 45m on FINAL (+6.5pp) and at 5m on FINAL2/SEPT (+3.5/+3.1pp), but fails at 15m on FINAL2 (50.46% vs 53.78% plain) and at 45m on SEPT (−0.6pp). The Nov 29 σ-ladder (tighter σ = more accurate, rarer) does not hold as a rule across folds and horizons. At n = 88–207 per window, the 3σ gains are within 1–1.5 standard errors. **Not a verified enhancer.**

### Fade confirmations and restrictions — NO RELIABLE GAIN

45m fade, pooled FINAL+FINAL2 / all five folds:

| variant | FINAL+FINAL2 | all 5 |
|---------|-------------|-------|
| plain | 62.51% (n=707) | 61.76% (n=1,564) |
| + 15m confirm | 63.61% (n=610) | 61.27% (n=1,309) |
| + board-agree | 62.79% (n=696) | 62.17% (n=1,512) |
| kitchen sink (confirm + board-agree) | 63.89% (n=601) | 61.74% (n=1,265) |
| liquid only | ~62% | ~61% |
| F7-coins only | ~62% | ~62% |

Per-fold, every one of these flips sign: confirm15 is +1.2/+1.0pp on FINAL/FINAL2 but −0.2/−0.9/−2.6pp on B/A/SEPT. Kitchen sink is +1.5/+1.3pp on FINAL/FINAL2 but −0.9/−0.7pp on A/B and −1.8pp on SEPT. The Nov 29 multi-confirm +1.1pp and board-agree ~+0.5pp do not replicate as rules. **The plain 2σ fade is the fade; the decorations are noise.**

### The union — REFUTED

F7 ∪ fade-state (speak whenever either fires): 49.97–52.43% direction at 4.7–9.4% coverage, pooled 50.54% (FINAL+FINAL2) / 50.78% (all five). The union is dominated by fade-state calls (fade-only 12,666–70,864 bars vs F7-only 3,282–13,457), which are ~50%, so the union dilutes F7 to chance. **Speaking more is the opposite of the point.**

## The precedence system — F7 alone wins

One call max per (1m bar, coin), precedence F7 > fade45 > fade15 > fade5, each scored at its own horizon:

| fold | system pooled | F7 alone | fade45 leg | fade15 leg | fade5 leg | calls/day |
|------|--------------|----------|------------|------------|-----------|-----------|
| A | 64.13% (n=4,639) | 65.13% | 72.92% (n=96) | 48.64% (n=294) | 64.47% (n=833) | 467 |
| B | 61.21% (n=6,267) | 64.74% | 62.03% (n=158) | 51.57% (n=477) | 52.98% (n=1,310) | 631 |
| FINAL | 62.61% (n=6,371) | 66.22% | 60.65% (n=216) | 51.21% (n=414) | 55.25% (n=1,419) | 641 |
| FINAL2 | 59.47% (n=12,942) | 63.80% | 63.90% (n=482) | 51.37% (n=1,131) | 51.37% (n=3,385) | 765 |
| SEPT | 58.09% (n=21,610) | 59.57% | 59.22% (n=586) | 57.47% (n=1,552) | 53.66% (n=4,799) | 723 |

Pooled system: **60.51% (FINAL+FINAL2, n=19,313) / 59.91% (all five, n=51,829)** — worse than F7 alone on every fold (−1.0 to −4.3pp). The fade15/fade5 legs contribute thousands of calls at ~51–57% and drag the pool down; the fade45 leg (the only one that doesn't dilute) fires only 10–28 times/day. **The precedence system is refuted as a combination. The best system in this study is a single rule: F7 at q90, silent otherwise.** (Pooled system MAE is not reported: it mixes 1m targets (~0.07pp) with 45m targets (~0.8pp), so the number is meaningless; direction is the comparable metric.)

## Own-horizon fade — the second verified selective rule, unchanged

For completeness, the fade at its own horizon, pooled FINAL+FINAL2 / all five folds:

| horizon | FINAL+FINAL2 | all 5 | coverage of H-bars |
|---------|-------------|-------|-------------------|
| 5m down | 53.16% (n=5,532) | 53.61% (n=13,434) | 2.5–3.1% |
| 15m down | 53.99% (n=1,889) | 54.72% (n=4,517) | 2.3–3.3% |
| 45m down | 62.51% (n=707) | 61.76% (n=1,564) | 1.3–3.5% |

The 45m fade remains the second verified selective rule (the 5m/15m legs are real but weak, ~53–55%). Its MAE beats zero by ~1–2.5% on FINAL/FINAL2 (e.g. FINAL 0.844 vs 0.859 zero). It fires ~10–28 times/day across 29 coins. It does not combine with F7 — the two rules live on different clocks and should be run as **two separate selective systems**, not one.

## Regime sensitivity — September is the warning

Every rule scores lowest on SEPT, the longest window:

| rule | SEPT | FINAL | FINAL2 |
|------|------|-------|--------|
| F7 q90 | 59.57% | 66.22% | 63.80% |
| fade45 | 58.96% | 60.55% | 63.39% |
| system pooled | 58.09% | 62.61% | 59.47% |
| C1C4 | 52.40% | 54.53% | 54.55% |

September 2026 was a different regime (pre-crash chop; the Oct/Nov windows sit in the run-up to the Dec 3–6 crash and its recovery). The selective rules are regime-sensitive, and the Oct/Nov headline numbers flatter them. **The honest claim for F7 is ~60–66% depending on regime, with 59.57% on the longest window — not "66%".** Any future claim about F7 needs a fresh 30-day window; a single 10-day window proves nothing at these n.

## MAE — direction is real, magnitude is barely there

Raw F7 predictions are far too large (raw MAE 0.14–0.30pp vs zero 0.07–0.14pp — the −160% vs-zero figures in the JSON). After train-fitted affine calibration, F7 magnitude beats zero on all five folds, but only by 2–7%: FINAL 0.0658 vs 0.0710, FINAL2 0.0803 vs 0.0854, A 0.0695 vs 0.0739, B 0.0706 vs 0.0751, SEPT 0.0941 vs 0.0963. The fade45 magnitude beats zero by ~1–2.5%. **Direction is the edge; magnitude is a hairline.** Any use of these rules must be direction-first, with calibrated magnitudes treated as weak.

## Falsification conditions

- **F7 as a >65% rule is already falsified as a general claim:** SEPT scores 59.57% (n = 14,673, SE 0.41). The >65% readings hold only for the Oct/Nov windows. If a fresh 30-day window scores <60%, the rule's usable band is 55–60%, and the q90 threshold should be re-examined rather than defended.
- **F7 as a >60% rule** is falsified if two consecutive fresh 30-day windows score <58% (below that, the edge is within noise of the 52.8% full-coverage ceiling's selective premium).
- **The fade45 rule** is falsified if a fresh 30-day window scores <55% (it scored 58.96% on SEPT; the Nov 11 fragility note above shows single days move it by 3pp, so judge it on 30-day windows only, never 10-day ones).
- **Any future combination** must beat F7 alone on both legs of a fresh pair of windows, with n ≥ 300 in the intersection, before it is called an improvement. The bar set by this study is high on purpose: five combinations were tried, none cleared it.

## Recommended selective system (spec, not a build)

If Cian wants the selective model built as a live system, the spec this study supports is:

1. **F7 at q90 as the 1-minute system.** PAT4 ridge, C1+C4 gate, agree + opp + top-10 + |pred| ≥ q90 (train-fitted per refit window). Silent otherwise (~98.7% of bars). Refit the ridge and re-fit q90 on a rolling 30-day train; re-score on rolling 30-day test. Report direction WITH coverage every window.
2. **45m down-fade as a separate system.** 2σ, trailing-30d σ, m fitted on train. ~10–28 calls/day. Do not merge it with F7, do not gate either on the other.
3. **Nothing else from this study ships.** No q98/q99, no 3σ, no confirmations, no kitchen sink, no union, no precedence pool.
4. **q95 as an option, not a default:** +1.2pp pooled at half the coverage. Worth offering Cian as a choice (fewer, slightly better calls), not silently adopted.

This spec is a recommendation only. No predictor code was modified in this study; the published predictor is untouched. A build would need Cian's go-ahead and would live on a new branch under the usual batching rules.

## Context from the sibling directions (not this study's findings)

Per the overnight alignment synthesis (2026-12-10), three of the five parallel directions have reported: the weekend-bridge BTC leg is **falsified** (48/96 direction, exactly 50.0%); the stocks-phrases forward test is **63% among sharp outcomes** (12 HIT / 7 WRONG / 3 MIXED / 27 MISS over 12 hours), well below the reverse rates; and **volatility expansion/contraction passes strongly** (62–68% at 1 hour across 29 coins, 65–76% at 1 day) — the first new verified rule since the down-fade, and a **vol rule, not a direction rule**. Flow features (direction 2) were still running at last update. The vol result is relevant here only as a candidate input for future selective work: a selective system that predicts *whether the next bar will be large* (vol) rather than *which way it goes* (direction) is a different question, and direction 1's evidence says that question has more signal in it. It was not tested in this study and no vol feature was added to F7.

## Reproducibility

- Harness: `~/workspace/research/selective-model/selective_combos.py` (stdlib + numpy/pandas only; reuses `pklib.load_cache`, `wf_harness5` PAT4 ridge and eval helpers from the predictor directory, read-only).
- Results: `~/workspace/research/selective-model/selective_combos_2026-12-10.json` (per-fold cells, system view, union counts).
- Verification copy of the original fade script: `~/workspace/research/selective-model/verify_fade_original.py` + `verify_fade_original_20261210.json` (reproduces published fade numbers exactly).
- Runtime notes: the first two harness runs died silently during feature computation. Cause found by probing: orphaned `nohup … &` children are reaped by the runtime after a few minutes; the computation itself completes in 66s foreground (3.4GB peak RSS on the Jul-1-sliced grid, 227,520 rows). The final run was launched attached (no `nohup`), completed in ~35s of fold time after ~70s of features. The Jul 1 slice (vs the May 1 cache start) truncates 90-day lookback features for the earliest train rows and accounts for the 0.03–0.05pp F7 replication gaps; it does not affect any test row.
- Data: 1-min cache `cache_1min.npz` (315,360 rows, 29 coins, May 1 – Dec 5); multi-horizon bars `bars_multi.npz`; 1-hour files were not used as ground truth anywhere in this study.
